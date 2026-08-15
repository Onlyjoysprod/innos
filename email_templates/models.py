# email_templates/models.py

import bleach
from django.db import models
from django.contrib.auth import get_user_model

User = get_user_model()

TEMPLATE_TYPE_CHOICES = [
    ('booking_email', 'Письмо с бронью'),
]

ALLOWED_HTML_TAGS = [
    'p', 'br', 'b', 'strong', 'i', 'em', 'u', 'a', 'ul', 'ol', 'li', 'span', 'div',
    'h1', 'h2', 'h3', 'blockquote', 'table', 'thead', 'tbody', 'tr', 'td', 'th', 'img',
]
ALLOWED_HTML_ATTRIBUTES = {
    'a': ['href', 'title', 'target'],
    'img': ['src', 'alt', 'width', 'height'],
    # 'style' сознательно не разрешён — bleach без отдельного css_sanitizer
    # (tinycss2) не фильтрует содержимое style вообще, просто пропускает как
    # есть (NoCssSanitizerWarning), а не проверяет на CSS-инъекции.
    '*': ['class'],
}
ALLOWED_HTML_PROTOCOLS = ['http', 'https', 'mailto']


class EmailTemplate(models.Model):
    """
    Настраиваемый владельцем блок, который подмешивается в унифицированное
    письмо о брони (bookings.notifications) — название блока + текст, plain
    или HTML. Ровно один активный шаблон на (user, template_type) — см.
    save(). Лимит количества — accounts.Tariff.max_email_templates
    (см. email_templates.views.EmailTemplateViewSet.perform_create).
    """
    CONTENT_FORMAT_CHOICES = [
        ('plain', 'Обычный текст'),
        ('html', 'HTML'),
    ]

    user = models.ForeignKey(
        User, on_delete=models.CASCADE, related_name='email_templates', verbose_name='Владелец'
    )
    template_type = models.CharField(
        max_length=30, choices=TEMPLATE_TYPE_CHOICES, default='booking_email', verbose_name='Тип шаблона'
    )
    title = models.CharField(max_length=255, verbose_name='Название блока')
    content = models.TextField(blank=True, verbose_name='Текст блока')
    content_format = models.CharField(
        max_length=10, choices=CONTENT_FORMAT_CHOICES, default='plain', verbose_name='Формат текста'
    )
    is_active = models.BooleanField(
        default=False, verbose_name='Активен',
        help_text='Ровно один активный шаблон на владельца и тип — назначение нового снимает '
                   'флаг с предыдущего (см. save()).'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        db_table = 'email_templates'
        verbose_name = 'Email-шаблон'
        verbose_name_plural = 'Email-шаблоны'
        ordering = ['-created_at']

    def __str__(self):
        return f'{self.title} ({self.get_template_type_display()})'

    def save(self, *args, **kwargs):
        # HTML — только доверенный владельцем себе же (и своим гостям)
        # контент, но всё равно проходит через allowlist-санитизацию —
        # вырезает <script>, on*-обработчики, javascript:-ссылки и всё
        # остальное вне allowlist. plain не нуждается в санитизации —
        # автоэкранирование шаблона письма само нейтрализует HTML.
        if self.content_format == 'html':
            self.content = bleach.clean(
                self.content or '',
                tags=ALLOWED_HTML_TAGS,
                attributes=ALLOWED_HTML_ATTRIBUTES,
                protocols=ALLOWED_HTML_PROTOCOLS,
                strip=True,
            )
        super().save(*args, **kwargs)
        if self.is_active:
            EmailTemplate.objects.filter(
                user_id=self.user_id, template_type=self.template_type, is_active=True
            ).exclude(pk=self.pk).update(is_active=False)
