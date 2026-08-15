from django.contrib import admin
from .models import EmailTemplate


@admin.register(EmailTemplate)
class EmailTemplateAdmin(admin.ModelAdmin):
    list_display = ['id', 'title', 'get_owner', 'template_type', 'content_format', 'is_active', 'created_at']
    list_filter = ['template_type', 'content_format', 'is_active', 'created_at']
    search_fields = ['title', 'content']
    list_display_links = ['id', 'title']
    readonly_fields = ['created_at', 'updated_at']
    autocomplete_fields = ['user']

    fieldsets = (
        ('Основная информация', {
            'fields': ('user', 'template_type', 'title', 'content_format', 'content')
        }),
        ('Статус', {
            'fields': ('is_active', 'created_at', 'updated_at')
        }),
    )

    def get_owner(self, obj):
        return obj.user.username if obj.user else '-'

    get_owner.short_description = 'Владелец'
