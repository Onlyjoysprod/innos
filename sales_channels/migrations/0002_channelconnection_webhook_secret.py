import uuid

from django.db import migrations, models


def _generate_webhook_secret():
    return uuid.uuid4().hex


class Migration(migrations.Migration):

    dependencies = [
        ('sales_channels', '0001_initial'),
    ]

    operations = [
        migrations.AddField(
            model_name='channelconnection',
            name='webhook_secret',
            field=models.CharField(
                default=_generate_webhook_secret,
                editable=False,
                max_length=64,
                unique=True,
                db_index=True,
                verbose_name='Секрет вебхука',
                help_text='Генерируется автоматически при создании подключения. НЕ совпадает с '
                          'User.public_key (тот встраивается в публичный скрипт виджета бронирования — '
                          'не секрет по дизайну) — сообщается только настоящему каналу продаж при '
                          'настройке его исходящего вебхука. См. sales_channels.webhooks.channel_webhook.',
            ),
            preserve_default=False,
        ),
    ]
