# innos/urls.py

from django.conf import settings
from django.contrib import admin
from django.urls import path, include
from django.views.static import serve as static_serve
from rest_framework.routers import DefaultRouter
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView

from accounts.views import (UserViewSet, TariffViewSet, TransactionViewSet, RegisterView, ConfirmEmailView,
                            PasswordResetRequestView, PasswordResetConfirmView, PasswordResetConfirmCheckView,
                            CustomTokenObtainPairView, CookieTokenRefreshView, LogoutView, ResendConfirmationView,
                            StaffViewSet, TariffAddonViewSet, UserTariffAddonViewSet)
from hotels.views import HotelViewSet
from units.views import UnitViewSet, UnitCategoryViewSet
from services.views import ServiceViewSet
from bookings.views import GuestViewSet, BookingViewSet
from uploads.views import UploadViewSet
from core.views import PingViewSet
from dashboard.views import DashboardViewSet
from payments.views import (
    PaymentViewSet, PaymentProviderViewSet,
    TariffDebtViewSet, ServiceFeeDebtViewSet, DebtSettlementViewSet, DebtViewSet,
)
from payments.views_public import TestPaymentPageView
from payments.webhooks import payment_webhook
from sales_channels.views import SalesChannelViewSet, ChannelConnectionViewSet, UnitChannelMappingViewSet
from sales_channels.webhooks import channel_webhook
from rateplans.views import (
    RatePlanViewSet, RatePlanPeriodViewSet, RatePlanRestrictionViewSet, RatePlanCancellationPeriodViewSet,
)
from notifications.views import NotificationViewSet
from widget.views import WidgetViewSet
from email_templates.views import EmailTemplateViewSet

router = DefaultRouter()

# Accounts
router.register(r'users', UserViewSet)
router.register(r'staff', StaffViewSet, basename='staff')
router.register(r'tariffs', TariffViewSet)
router.register(r'transactions', TransactionViewSet, basename='transaction')
router.register(r'tariff-addons', TariffAddonViewSet, basename='tariff-addon')
router.register(r'my-tariff-addons', UserTariffAddonViewSet, basename='my-tariff-addon')

# Hotels
router.register(r'hotels', HotelViewSet)

# Units (номера отелей + самостоятельные единицы размещения)
router.register(r'units', UnitViewSet)
router.register(r'unit-categories', UnitCategoryViewSet)

# Тарифные планы (цены задаются здесь, а не напрямую на юнитах)
router.register(r'rate-plans', RatePlanViewSet, basename='rate-plan')
router.register(r'rate-plan-periods', RatePlanPeriodViewSet, basename='rate-plan-period')
router.register(r'rate-plan-restrictions', RatePlanRestrictionViewSet, basename='rate-plan-restriction')
router.register(r'rate-plan-cancellation-periods', RatePlanCancellationPeriodViewSet, basename='rate-plan-cancellation-period')

# Services
router.register(r'services', ServiceViewSet)

# Bookings
router.register(r'guests', GuestViewSet)
router.register(r'bookings', BookingViewSet)

# Core
router.register(r'utils', PingViewSet, basename='utils')

# Uploads
router.register(r'uploads', UploadViewSet)

# Dashboard
router.register(r'dashboard', DashboardViewSet, basename='dashboard')

# Payments
router.register(r'payments', PaymentViewSet, basename='payment')
router.register(r'payment-providers', PaymentProviderViewSet, basename='payment-provider')
router.register(r'tariff-debts', TariffDebtViewSet, basename='tariff-debt')
router.register(r'service-fee-debts', ServiceFeeDebtViewSet, basename='service-fee-debt')
router.register(r'debt-settlements', DebtSettlementViewSet, basename='debt-settlement')
router.register(r'debt', DebtViewSet, basename='debt')

# Каналы продаж
router.register(r'sales-channels', SalesChannelViewSet, basename='sales-channel')
router.register(r'channel-connections', ChannelConnectionViewSet, basename='channel-connection')
router.register(r'unit-channel-mappings', UnitChannelMappingViewSet, basename='unit-channel-mapping')

# In-app уведомления
router.register(r'notifications', NotificationViewSet, basename='notification')

# Виджеты (владельческий CRUD — публичная часть отдельно, вне /v1/, см. ниже)
router.register(r'widget-configs', WidgetViewSet, basename='widget-config')
router.register(r'email-templates', EmailTemplateViewSet)

# Версионированное API. Схема/докс/админка/вебхук провайдера намеренно
# остаются вне /v1/ — это инфраструктурные пути, не часть версии бизнес-API
# (вебхук настраивается один раз у провайдера и не должен меняться от
# версии к версии; схема/докс показывают всё, что реально задеплоено).
v1_patterns = [
    path('', include(router.urls)),
    path('token/', CustomTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('token/refresh/', CookieTokenRefreshView.as_view(), name='token_refresh'),
    path('logout/', LogoutView.as_view(), name='logout'),
    # Регистрация
    path('register/', RegisterView.as_view(), name='register'),
    path('confirm-email/<uuid:token>/', ConfirmEmailView.as_view(), name='confirm-email'),
    path('resend-confirmation/', ResendConfirmationView.as_view(), name='resend-confirmation'),
    # Восстановление пароля
    path('password-reset/', PasswordResetRequestView.as_view(), name='password-reset'),
    # GET-проверка токена (со ссылкой из письма)
    path('password-reset/confirm/<str:uidb64>/<str:token>/', PasswordResetConfirmCheckView.as_view(),
         name='password-reset-confirm'),
    # POST-установка нового пароля (без параметров в URL)
    path('password-reset/confirm/', PasswordResetConfirmView.as_view(), name='password-reset-confirm-post'),
]

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
    path('api/payments/webhook/<slug:provider_slug>/', payment_webhook, name='payment-webhook'),
    # Страница-эмулятор тестового провайдера (payments.handlers.TestPaymentHandler)
    # — вне /api/, обычная HTML-страница для перехода браузером, не JSON-эндпоинт.
    path('payments/test-pay/<str:external_id>/', TestPaymentPageView.as_view(), name='test-payment-page'),
    path('api/channels/webhook/<slug:channel_slug>/<str:webhook_secret>/', channel_webhook, name='channel-webhook'),
    path('api/widget/', include('widget.urls')),
    path('api/v1/', include(v1_patterns)),
]

# django.conf.urls.static.static() тут НЕ подходит — эта функция сама
# внутри себя no-op'ится, если settings.DEBUG=False (см. её исходник),
# независимо от того, что вызывающий код не оборачивает её в
# `if settings.DEBUG:` сам. На реальном проде (DEBUG=False, без отдельного
# nginx/CDN перед медиа) это означало 404 на все загруженные фото — баг
# обнаружился только при первом реальном прогоне с DEBUG=False, раньше
# всегда крутили с DEBUG=True. django.views.static.serve, подключённый
# напрямую как обычный path(), от DEBUG не зависит.
#
# serve не самый быстрый способ отдавать файлы под нагрузкой, но для
# MVP-деплоя (без отдельного nginx для /media/) это сильно проще, чем
# требовать reverse-proxy с самого начала. Когда трафика/файлов станет
# много — заменить на nginx location /media/ или S3-совместимое хранилище
# с CDN, эндпоинты приложения менять не придётся.
urlpatterns += [
    path('media/<path:path>', static_serve, {'document_root': settings.MEDIA_ROOT}),
]
