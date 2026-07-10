# uploads/admin.py

from django.contrib import admin
from django.db import models
from django.utils.html import format_html
from .models import Upload


class UploadOwnerFilter(admin.SimpleListFilter):
    """Фильтр по владельцу для загрузок"""
    title = 'Владелец'
    parameter_name = 'owner'

    def lookups(self, request, model_admin):
        from django.contrib.auth import get_user_model
        User = get_user_model()

        owners = User.objects.filter(
            models.Q(hotels__uploads__isnull=False) |
            models.Q(hotels__units__uploads__isnull=False) |
            models.Q(standalone_units__uploads__isnull=False)
        ).distinct()

        return [(owner.id, owner.username) for owner in owners]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(
                models.Q(hotel__user_id=self.value()) |
                models.Q(unit__hotel__user_id=self.value()) |
                models.Q(unit__owner_id=self.value()) |
                models.Q(category__hotel__user_id=self.value())
            )
        return queryset


class UploadInline(admin.TabularInline):
    model = Upload
    extra = 1
    fields = ['file', 'media_type', 'alt_text', 'order', 'is_main']
    show_change_link = True
    max_num = 10


@admin.register(Upload)
class UploadAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'get_parent', 'get_owner', 'file_preview', 'media_type', 'order',
        'is_main', 'is_logo', 'created_at'
    ]
    list_filter = ['media_type', 'is_main', 'is_logo', 'created_at', UploadOwnerFilter]
    search_fields = ['hotel__name', 'unit__name', 'category__name', 'alt_text']
    list_display_links = ['id']
    readonly_fields = ['created_at', 'updated_at']
    list_per_page = 20
    ordering = ['-created_at']

    def get_parent(self, obj):
        if obj.hotel:
            return f"Отель: {obj.hotel.name}"
        elif obj.unit:
            return f"Единица: {obj.unit.name}"
        elif obj.category:
            return f"Категория: {obj.category.name}"
        return "-"

    get_parent.short_description = 'Привязан к'

    def get_owner(self, obj):
        if obj.hotel:
            return obj.hotel.user.username
        elif obj.unit:
            return obj.unit.user.username if obj.unit.user else "-"
        elif obj.category:
            return obj.category.hotel.user.username
        return "-"

    get_owner.short_description = 'Владелец'

    def file_preview(self, obj):
        if obj.file and obj.media_type == 'image':
            try:
                return format_html(
                    '<img src="{}" width="50" height="50" style="object-fit: cover;" />',
                    obj.file.url
                )
            except Exception:
                return '🖼️'
        elif obj.file and obj.media_type == 'video':
            return '🎬 Видео'
        elif obj.file and obj.media_type == 'document':
            return '📄 Документ'
        return '-'

    file_preview.short_description = 'Превью'