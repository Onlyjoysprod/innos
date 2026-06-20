# images/admin.py

from django.contrib import admin
from django.db import models
from .models import Image


class ImageOwnerFilter(admin.SimpleListFilter):
    """Фильтр по владельцу для изображений"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        from django.contrib.auth import get_user_model
        User = get_user_model()

        # Получаем всех пользователей, у которых есть изображения
        # через отели, номера или апартаменты
        owners = User.objects.filter(
            models.Q(hotels__images__isnull=False) |
            models.Q(hotels__rooms__images__isnull=False) |
            models.Q(apartments__images__isnull=False)
        ).distinct()

        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                models.Q(hotel__user_id=self.value()) |
                models.Q(room__hotel__user_id=self.value()) |
                models.Q(apartment__user_id=self.value())
            )
        return queryset


class ImageInline(admin.TabularInline):
    model = Image
    extra = 1
    fields = ['image', 'alt_text', 'order', 'is_main']
    show_change_link = True
    max_num = 10


@admin.register(Image)
class ImageAdmin(admin.ModelAdmin):
    list_display = ['id', 'get_parent', 'get_owner', 'image', 'order', 'is_main', 'created_at']
    list_filter = ['is_main', 'created_at', ImageOwnerFilter]
    search_fields = ['hotel__name', 'room__name', 'apartment__name', 'alt_text']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    list_per_page = 20
    ordering = ['-created_at']

    def get_parent(self, obj):
        if obj.hotel:
            return f"Отель: {obj.hotel.name}"
        elif obj.room:
            return f"Номер: {obj.room.name}"
        elif obj.apartment:
            return f"Апартаменты: {obj.apartment.name}"
        return "-"

    get_parent.short_description = 'Привязан к'

    def get_owner(self, obj):
        """Получить владельца изображения"""
        if obj.hotel:
            return obj.hotel.user.username
        elif obj.room:
            return obj.room.hotel.user.username
        elif obj.apartment:
            return obj.apartment.user.username
        return "-"

    get_owner.short_description = 'Владелец'