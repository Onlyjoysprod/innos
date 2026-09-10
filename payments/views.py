# payments/views.py

from datetime import timedelta

from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, extend_schema_view, OpenApiParameter
from rest_framework import viewsets, status, permissions, mixins
from rest_framework.decorators import action
from rest_framework.renderers import BaseRenderer
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError, PermissionDenied
from rest_framework.filters import OrderingFilter
from django_filters.rest_framework import DjangoFilterBackend
from core.permissions import IsAccountOwner, get_effective_owner, resolve_owner_for_write
from .models import Payment, PaymentProvider, TariffDebt, ServiceFeeDebt, DebtSettlement
from .serializers import (
    PaymentSerializer, PaymentCreateSerializer, PaymentProviderSerializer, PaymentRefundSerializer,
    TariffDebtSerializer, ServiceFeeDebtSerializer, DebtSettlementSerializer, DebtActionSerializer,
    DebtPreviewSerializer,
)
from .filters_api import PaymentFilter

# Гость мог в этот самый момент находиться на реальной странице оплаты
# провайдера — синхронная гонка "владелец отменил service_fee / провайдер
# тем временем подтвердил оплату" привела бы к списанию денег с гостя при
# уже отменённой у нас брони. Ограничение только для service_fee — это
# единственный вид платежа, где реально есть посторонний гость на стороне
# провайдера прямо сейчас; created_at платежа за подписку/баланс отменяет
# сам владелец, гонки с третьей стороной там нет.
SERVICE_FEE_CANCEL_MIN_AGE = timedelta(hours=1)


class CSVRenderer(BaseRenderer):
    """
    Только для декларации content-type в OpenAPI-схеме (см. PaymentViewSet.export)
    — сам экшен возвращает готовый HttpResponse напрямую, минуя рендереры DRF,
    так что render() здесь никогда реально не вызывается.
    """
    media_type = 'text/csv'
    format = 'csv'

    def render(self, data, accepted_media_type=None, renderer_context=None):
        return data


class PaymentViewSet(mixins.ListModelMixin, mixins.RetrieveModelMixin, mixins.CreateModelMixin,
                      viewsets.GenericViewSet):
    # update/partial_update/destroy намеренно не подключены (не ModelViewSet):
    # прямое изменение платежа в обход retry/cancel/refund/request_refund
    # пропускает всю бизнес-логику этих экшенов (проверки статуса,
    # идемпотентность, начисление баланса) — тот же принцип, что и запрет
    # прямого PATCH Booking.status в обход cancel_booking().
    #
    # Менеджер видит платежи (для операционки — знать, оплачена ли бронь),
    # но создавать/повторять/отменять/возвращать платежи не может —
    # IsAccountOwner пропускает только чтение для не-владельца.
    permission_classes = [permissions.IsAuthenticated, IsAccountOwner]
    filter_backends = [DjangoFilterBackend, OrderingFilter]
    filterset_class = PaymentFilter
    ordering_fields = ['created_at', 'paid_at', 'amount', 'status']

    def get_serializer_class(self):
        if self.action == 'create':
            return PaymentCreateSerializer
        return PaymentSerializer

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return Payment.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            return Payment.objects.filter(user=owner) if owner else Payment.objects.none()
        return Payment.objects.filter(user=user.effective_owner)
    
    # get_serializer_class() отдаёт PaymentCreateSerializer (write-only поля)
    # для валидации входа — но реально возвращаем ниже полный PaymentSerializer
    # (id/status/payment_url и т.д., см. create()). Без явного responses=
    # drf-spectacular строил бы схему ответа по PaymentCreateSerializer, и
    # сгенерированный фронтенд-тип не содержал бы полей, которые реально
    # приходят в JSON (тот же класс проблемы, что был у NotificationViewSet
    # .unread_count/.mark_all_read).
    @extend_schema(request=PaymentCreateSerializer, responses=PaymentSerializer)
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        payment = serializer.save()
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=None, responses={200: OpenApiTypes.BINARY})
    @action(detail=False, methods=['get'], renderer_classes=[CSVRenderer])
    def export(self, request):
        """CSV-выгрузка платежей с учётом текущих фильтров/прав (те же query-параметры, что и у списка)."""
        import csv
        from django.http import HttpResponse

        queryset = self.filter_queryset(self.get_queryset()).select_related('user', 'provider', 'booking')
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = 'attachment; filename="payments.csv"'
        response.write('﻿')
        writer = csv.writer(response)
        writer.writerow([
            'ID', 'Пользователь', 'Бронь', 'Тип', 'Статус', 'Сумма', 'Валюта', 'Комиссия',
            'Провайдер', 'Создан', 'Оплачен',
            'Возвращено', 'Дата возврата', 'Запрошен возврат',
            'Сумма возврата гостю', 'Штраф за отмену', 'Комиссия эквайринга при возврате',
        ])
        for payment in queryset:
            writer.writerow([
                payment.id, str(payment.user), payment.booking.booking_number if payment.booking else '',
                payment.get_payment_type_display(), payment.get_status_display(), payment.amount,
                payment.currency, payment.commission,
                payment.provider.name if payment.provider else '', payment.created_at, payment.paid_at,
                payment.refunded_amount, payment.refunded_at, payment.refund_requested_at,
                payment.refund_amount, payment.refund_penalty_amount, payment.refund_provider_fee_amount,
            ])
        return response

    @extend_schema(request=None, responses={200: PaymentSerializer})
    @action(detail=True, methods=['post'])
    def retry(self, request, pk=None):
        """Повторно создать платёж у провайдера (если статус created или failed)."""
        payment = self.get_object()
        if payment.status not in ['created', 'failed']:
            raise ValidationError(_("Платёж нельзя повторить в текущем статусе"))

        from .handlers import get_handler
        handler = get_handler(payment.provider)
        result = handler.create_payment(payment)

        payment.external_id = result['external_id']
        payment.payment_url = result['payment_url']
        payment.external_status = result['external_status']
        payment.status = 'pending'
        payment.save()

        return Response(PaymentSerializer(payment).data)

    @extend_schema(request=None, responses={200: PaymentSerializer})
    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """
        Отменить незавершённый платёж (created/pending).

        subscription — вручную через этот эндпоинт отменить нельзя вовсе:
        зависший платёж за подписку отменяется автоматически при оформлении
        нового тарифа (см. payments.services.create_subscription_payment) —
        отдельный ручной шаг тут только путал бы, не давая ничего, чего
        нельзя получить оформлением нужного тарифа напрямую.

        service_fee — дополнительно запрещено отменять раньше
        SERVICE_FEE_CANCEL_MIN_AGE с момента создания (см. её докстринг —
        гонка с гостем на реальной странице оплаты). Отмена такого платежа
        автоматически отменяет и связанную с ним awaiting_payment бронь
        (apply_payment_status_update — та же логика, что и у отказа/неуспеха
        оплаты, иначе бронь осталась бы висеть в этом статусе бесконечно).
        """
        payment = self.get_object()
        if payment.status not in ['created', 'pending']:
            raise ValidationError({'detail': _('Отменить можно только платёж в статусе created или pending')})

        if payment.payment_type == 'subscription':
            raise ValidationError({
                'detail': _(
                    'Платежи за подписку нельзя отменить вручную — оформите нужный тариф напрямую '
                    '(POST /api/tariffs/{id}/subscribe/), зависший платёж отменится автоматически'
                )
            })

        if payment.payment_type == 'service_fee':
            age = timezone.now() - payment.created_at
            if age < SERVICE_FEE_CANCEL_MIN_AGE:
                remaining_minutes = int((SERVICE_FEE_CANCEL_MIN_AGE - age).total_seconds() // 60) + 1
                raise ValidationError({
                    'detail': _(
                        'Гость мог только что начать оплату — отменить сервисный сбор можно не раньше '
                        'чем через час после его создания (осталось: %(minutes)s мин.)'
                    ) % {'minutes': remaining_minutes}
                })
            from .services import apply_payment_status_update
            apply_payment_status_update(payment, 'canceled')
        else:
            payment.status = 'canceled'
            payment.save()
        return Response(PaymentSerializer(payment).data)

    @extend_schema(request=PaymentRefundSerializer, responses={200: PaymentSerializer})
    @action(detail=True, methods=['post'])
    def refund(self, request, pk=None):
        """
        Вернуть деньги гостю. Для manual (оплата проживания напрямую
        владельцу — например, платёж завели по ошибке) — свободно доступно
        владельцу, это просто бухгалтерская пометка, без реального возврата
        денег через провайдера (владелец и получал их не через платформу).
        Поддерживает частичный возврат — необязательный amount в теле
        (по умолчанию весь остаток, amount - refunded_amount), см.
        Payment.process_refund(). Повторный вызов на частично возвращённом
        платеже — штатный способ донабрать остаток.

        Для service_fee — НЕДОСТУПНО владельцу вообще: это деньги, которые
        платформа сама приняла через свой эквайринг, реальный возврат —
        только на стороне платформы (суперпользователь/поддержка), у
        владельца нет права им управлять. Владельцу для этого случая — см.
        POST /payments/{id}/request_refund/ (заявка в поддержку, доступна
        только для уже отменённой брони). amount из тела для service_fee
        игнорируется — провайдеру возвращаем всегда целиком (осознанное
        решение, частичный возврат через эквайринг не поддерживаем).

        Возврат оплаты подписки/баланса семантически сложнее (нужно ли
        отзывать уже выданные дни доступа?) и не входил в исходный запрос,
        поэтому явно отклоняется, а не обрабатывается молча неправильно.

        status=refund_pending тоже допустим — это повторная попытка после
        того, как предыдущий вызов не получил success от обработчика (сеть
        подвела/провайдер отказал) — актуально только для service_fee, см.
        Payment.process_refund().
        """
        payment = self.get_object()
        if payment.status not in ('paid', 'refund_pending'):
            raise ValidationError({
                'detail': _('Вернуть можно только оплаченный платёж или повторить незавершённый возврат')
            })
        if payment.payment_type == 'service_fee':
            if not request.user.is_superuser:
                raise PermissionDenied(
                    _('Возврат сервисного сбора выполняет платформа, владельцу недоступно напрямую. '
                      'Оставьте заявку через POST /payments/{id}/request_refund/.')
                )
            payment.process_refund()
        elif payment.payment_type == 'manual':
            serializer = PaymentRefundSerializer(data=request.data)
            serializer.is_valid(raise_exception=True)
            payment.process_refund(amount=serializer.validated_data.get('amount'))
        else:
            raise ValidationError({
                'detail': _('Возврат пока поддерживается только для сервисного сбора и оплаты проживания напрямую')
            })

        return Response(PaymentSerializer(payment).data)

    @extend_schema(request=None, responses={200: PaymentSerializer})
    @action(detail=True, methods=['post'])
    def request_refund(self, request, pk=None):
        """
        Владелец оставляет заявку на возврат сервисного сбора — реальный
        возврат через провайдера ему недоступен (см. PaymentViewSet.refund),
        поэтому это только письмо в поддержку на ручную обработку. Доступно
        ТОЛЬКО для уже отменённой брони (booking.status='canceled') — пока
        бронь активна, вопрос о возврате не стоит вовсе.

        Идемпотентно (как bookings.services.request_channel_booking_cancellation):
        повторный вызов на уже запрошенном платеже письмо повторно не шлёт,
        просто возвращает текущее состояние — чтобы повторные клики владельца
        не заваливали почту поддержки дублями.
        """
        payment = self.get_object()
        if payment.payment_type != 'service_fee':
            raise ValidationError({'detail': _('Заявка на возврат доступна только для сервисного сбора')})
        if payment.status != 'paid':
            raise ValidationError({'detail': _('Заявку можно оставить только по оплаченному платежу')})
        if not payment.booking_id or payment.booking.status != 'canceled':
            raise ValidationError({'detail': _('Заявка на возврат доступна только для уже отменённой брони')})

        if not payment.refund_requested_at:
            from django.utils import timezone
            from .notifications import notify_support_service_fee_refund_requested

            payment.refund_requested_at = timezone.now()
            payment.save(update_fields=['refund_requested_at'])
            notify_support_service_fee_refund_requested(payment)

        return Response(PaymentSerializer(payment).data)


class PaymentProviderViewSet(viewsets.ReadOnlyModelViewSet):
    permission_classes = [permissions.IsAuthenticated]
    queryset = PaymentProvider.objects.filter(is_active=True)
    serializer_class = PaymentProviderSerializer


class _OwnerScopedDebtViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Общая часть истории начислений долга (оба реестра) — тот же принцип
    scoping'а, что и у TransactionViewSet/PaymentViewSet: суперпользователь
    смотрит на владельца из X-Act-As-User, остальные — только своё. Плюс
    общий разбор ?month=/?year= для фильтрации по периоду и ?status= для
    фильтрации по состоянию погашения — что именно они означают (начисление
    или погашение; какие значения status допустимы), решает подкласс через
    _filter_by_period()/_filter_by_status().
    """
    permission_classes = [permissions.IsAuthenticated]

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            return self.model.objects.none()
        user = self.request.user
        if user.is_superuser:
            owner = get_effective_owner(self.request)
            qs = self.model.objects.filter(owner=owner) if owner else self.model.objects.none()
        else:
            qs = self.model.objects.filter(owner=user.effective_owner)
        qs = self._filter_by_period(qs)
        return self._filter_by_status(qs)

    def _parse_period_params(self):
        """
        month (YYYY-MM-DD, приоритетнее) или year (YYYY) из query — оба
        необязательны, отсутствие обоих значит "без фильтра по периоду".
        """
        from django.utils.dateparse import parse_date

        month_param = self.request.query_params.get('month')
        if month_param:
            month = parse_date(month_param)
            if not month:
                raise ValidationError({'detail': _('month должен быть в формате YYYY-MM-DD')})
            return month, None
        year_param = self.request.query_params.get('year')
        if year_param:
            try:
                return None, int(year_param)
            except ValueError:
                raise ValidationError({'detail': _('year должен быть целым числом')})
        return None, None

    def _parse_status_param(self, allowed):
        status_param = self.request.query_params.get('status')
        if not status_param:
            return None
        if status_param not in allowed:
            raise ValidationError({
                'detail': _('status должен быть одним из: %(allowed)s') % {'allowed': ', '.join(allowed)}
            })
        return status_param

    def _filter_by_period(self, qs):
        return qs

    def _filter_by_status(self, qs):
        return qs


_PERIOD_PARAMETERS = [
    OpenApiParameter('month', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=False,
                      description='Фильтр по месяцу (YYYY-MM-DD, 1-е число). Приоритетнее year.'),
    OpenApiParameter('year', OpenApiTypes.INT, OpenApiParameter.QUERY, required=False,
                      description='Фильтр по году — игнорируется, если передан month.'),
]


@extend_schema_view(list=extend_schema(parameters=_PERIOD_PARAMETERS + [
    OpenApiParameter('status', OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                      enum=['settled', 'unsettled'],
                      description='Фильтр по состоянию погашения.'),
]))
class TariffDebtViewSet(_OwnerScopedDebtViewSet):
    """
    История начислений долга за тариф (начисляется через subscribe/
    автопродление/доп. услуги, см. payments.services). month/year фильтруют
    по TariffDebt.month (когда НАЧИСЛЕН).
    """
    model = TariffDebt
    queryset = TariffDebt.objects.all()
    serializer_class = TariffDebtSerializer

    def _filter_by_period(self, qs):
        month, year = self._parse_period_params()
        if month:
            return qs.filter(month=month)
        if year:
            return qs.filter(month__year=year)
        return qs

    def _filter_by_status(self, qs):
        status_param = self._parse_status_param(['settled', 'unsettled'])
        if status_param == 'settled':
            return qs.filter(settlement__isnull=False)
        if status_param == 'unsettled':
            return qs.filter(settlement__isnull=True)
        return qs


@extend_schema_view(list=extend_schema(parameters=_PERIOD_PARAMETERS + [
    OpenApiParameter('status', OpenApiTypes.STR, OpenApiParameter.QUERY, required=False,
                      enum=['settled', 'unsettled', 'reversed'],
                      description='Фильтр по состоянию погашения.'),
]))
class ServiceFeeDebtViewSet(_OwnerScopedDebtViewSet):
    """
    История начислений долга по сервисному сбору с ручных броней. month/year
    фильтруют по ServiceFeeDebt.month (когда НАЧИСЛЕН).
    """
    model = ServiceFeeDebt
    queryset = ServiceFeeDebt.objects.all()
    serializer_class = ServiceFeeDebtSerializer

    def _filter_by_period(self, qs):
        month, year = self._parse_period_params()
        if month:
            return qs.filter(month=month)
        if year:
            return qs.filter(month__year=year)
        return qs

    def _filter_by_status(self, qs):
        status_param = self._parse_status_param(['settled', 'unsettled', 'reversed'])
        if status_param == 'settled':
            return qs.filter(settlement__isnull=False, is_reversed=False)
        if status_param == 'unsettled':
            return qs.filter(settlement__isnull=True, is_reversed=False)
        if status_param == 'reversed':
            return qs.filter(is_reversed=True)
        return qs


@extend_schema_view(list=extend_schema(parameters=[
    OpenApiParameter('month', OpenApiTypes.DATE, OpenApiParameter.QUERY, required=False,
                      description='Фильтр по месяцу ПОГАШЕНИЯ (created_at), не начисления самого долга '
                                  '(YYYY-MM-DD, день игнорируется — учитываются только год+месяц). '
                                  'Приоритетнее year.'),
    OpenApiParameter('year', OpenApiTypes.INT, OpenApiParameter.QUERY, required=False,
                      description='Фильтр по году погашения (created_at) — игнорируется, если передан month.'),
]))
class DebtSettlementViewSet(_OwnerScopedDebtViewSet):
    """
    История погашений долга (обоих видов сразу, включая суперпользовательские).
    У DebtSettlement нет поля month (только created_at) — в отличие от
    TariffDebtViewSet/ServiceFeeDebtViewSet, month/year здесь фильтруют по
    ДАТЕ ПОГАШЕНИЯ, а не по месяцу, за который был начислен сам долг (долг
    одного месяца может быть погашен в другом).
    """
    model = DebtSettlement
    queryset = DebtSettlement.objects.all()
    serializer_class = DebtSettlementSerializer

    def _filter_by_period(self, qs):
        month, year = self._parse_period_params()
        if month:
            return qs.filter(created_at__year=month.year, created_at__month=month.month)
        if year:
            return qs.filter(created_at__year=year)
        return qs

    @extend_schema(request=None, responses={200: OpenApiTypes.BINARY})
    @action(detail=True, methods=['get'], renderer_classes=[CSVRenderer])
    def export(self, request, pk=None):
        """
        CSV-выгрузка позиций (обоих реестров), вошедших в это ОДНО погашение —
        get_object() уже применяет обычный owner-scoping (get_queryset()
        выше), отдельной проверки не нужно.
        """
        import csv
        from django.http import HttpResponse

        settlement = self.get_object()
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="debt-settlement-{settlement.id}.csv"'
        response.write('﻿')
        writer = csv.writer(response)
        writer.writerow(['Номер', 'Тип', 'Описание', 'Месяц', 'Сумма'])
        for debt in settlement.tariff_debts.select_related('tariff', 'addon').all():
            description = debt.addon.name if debt.addon_id else (debt.tariff.name if debt.tariff_id else '')
            writer.writerow([debt.reference, 'Тариф', description, debt.month, debt.amount])
        for debt in settlement.service_fee_debts.select_related('booking').all():
            description = debt.booking.booking_number if debt.booking_id else ''
            writer.writerow([debt.reference, 'Сервисный сбор', description, debt.month, debt.amount])
        return response


class DebtViewSet(viewsets.GenericViewSet):
    """
    Единые действия над долгом (тарифным и сервисным сразу — см. раздел 4
    плана): владелец гасит оплатой (провайдер/баланс/гибрид), суперпользователь
    отмечает оплаченным без оплаты (деньги получены напрямую) или списывает
    без оплаты (прощение долга — учитывается отдельно в статистике).
    Гранулярность — DebtActionSerializer: конкретные позиции (tariff_debt_ids/
    service_fee_debt_ids), месяц (months, резолвится в позиции ОБОИХ
    реестров), либо ничего — весь непогашенный остаток.
    """
    permission_classes = [permissions.IsAuthenticated, IsAccountOwner]
    serializer_class = DebtActionSerializer
    queryset = Payment.objects.none()

    def _resolve_owner(self, request):
        if request.user.is_superuser:
            return resolve_owner_for_write(request)
        return request.user.effective_owner

    def _scope_kwargs(self, validated_data):
        return {
            'months': validated_data.get('months'),
            'tariff_debt_ids': validated_data.get('tariff_debt_ids'),
            'service_fee_debt_ids': validated_data.get('service_fee_debt_ids'),
        }

    @extend_schema(
        parameters=[
            OpenApiParameter('months', OpenApiTypes.DATE, OpenApiParameter.QUERY, many=True, required=False,
                              description='Месяцы (YYYY-MM-DD, 1-е число) — резолвится в позиции ОБОИХ '
                                          'реестров долга за эти месяцы. Игнорируется, если переданы '
                                          'tariff_debt_ids/service_fee_debt_ids.'),
            OpenApiParameter('tariff_debt_ids', OpenApiTypes.INT, OpenApiParameter.QUERY, many=True, required=False,
                              description='Конкретные позиции тарифного долга.'),
            OpenApiParameter('service_fee_debt_ids', OpenApiTypes.INT, OpenApiParameter.QUERY, many=True,
                              required=False, description='Конкретные позиции долга по сервисному сбору.'),
        ],
        responses=DebtPreviewSerializer,
    )
    @action(detail=False, methods=['get'])
    def preview(self, request):
        """Сумма к оплате/бонус ДО подтверждения — те же параметры, что и pay, но в query string."""
        from django.utils.dateparse import parse_date
        from .services import compute_debt_settlement_preview

        owner = self._resolve_owner(request)
        raw_months = request.query_params.getlist('months')
        months = [parse_date(m) for m in raw_months] or None
        if months and any(m is None for m in months):
            raise ValidationError({'detail': _('months должны быть в формате YYYY-MM-DD')})
        tariff_debt_ids = [int(v) for v in request.query_params.getlist('tariff_debt_ids')] or None
        service_fee_debt_ids = [int(v) for v in request.query_params.getlist('service_fee_debt_ids')] or None
        preview = compute_debt_settlement_preview(
            owner, months=months, tariff_debt_ids=tariff_debt_ids, service_fee_debt_ids=service_fee_debt_ids
        )
        return Response({
            'tariff_total': preview['tariff_total'],
            'fee_total': preview['fee_total'],
            'bonus_total': preview['bonus_total'],
            'payable_amount': preview['payable_amount'],
        })

    @extend_schema(request=DebtActionSerializer, responses={201: PaymentSerializer})
    @action(detail=False, methods=['post'])
    def pay(self, request):
        from .services import create_debt_settlement_payment

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        owner = self._resolve_owner(request)

        provider = None
        provider_id = serializer.validated_data.get('provider_id')
        if provider_id:
            provider = PaymentProvider.objects.filter(pk=provider_id, is_active=True).first()
            if not provider:
                raise ValidationError({'detail': _('Провайдер не найден или неактивен')})

        payment = create_debt_settlement_payment(owner, provider=provider, **self._scope_kwargs(serializer.validated_data))
        return Response(PaymentSerializer(payment).data, status=status.HTTP_201_CREATED)

    def _superuser_settle(self, request, settled_via):
        if not request.user.is_superuser:
            raise PermissionDenied(_('Доступно только суперпользователю'))
        from .services import apply_debt_settlement

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        owner = resolve_owner_for_write(request)
        settlement = apply_debt_settlement(
            owner, settled_via=settled_via, settled_by=request.user, **self._scope_kwargs(serializer.validated_data)
        )
        return Response(DebtSettlementSerializer(settlement).data, status=status.HTTP_201_CREATED)

    @extend_schema(request=DebtActionSerializer, responses={201: DebtSettlementSerializer})
    @action(detail=False, methods=['post'])
    def mark_paid(self, request):
        return self._superuser_settle(request, 'superuser_paid')

    @extend_schema(request=DebtActionSerializer, responses={201: DebtSettlementSerializer})
    @action(detail=False, methods=['post'])
    def writeoff(self, request):
        return self._superuser_settle(request, 'superuser_writeoff')