# uploads/signals.py

import os
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from .models import Upload


def _remove_empty_dirs(dir_path):
    """Рекурсивно удаляет пустые папки вверх по дереву (до media/)."""
    if not os.path.exists(dir_path):
        return

    items = os.listdir(dir_path)
    items = [item for item in items if not item.startswith('.') and item != 'Thumbs.db']
    if items:
        return

    try:
        os.rmdir(dir_path)
    except OSError:
        return

    parent_dir = os.path.dirname(dir_path)
    if 'media' in parent_dir and os.path.basename(parent_dir) != 'media':
        _remove_empty_dirs(parent_dir)


@receiver(pre_delete, sender=Upload)
def delete_upload_file_on_delete(sender, instance, **kwargs):
    """
    Удаляет файл с диска и пустые папки при удалении записи Upload.

    Это единственная точка очистки файлов (модель Upload больше не
    переопределяет delete()): pre_delete срабатывает как при обычном
    instance.delete(), так и при bulk-удалении (queryset.delete()) и при
    каскадном удалении родителя (Hotel/Unit/UnitCategory/User) — а обычный
    delete() модели в этих случаях Django не вызывает.

    instance.file.path работает только на локальном хранилище (у S3 и
    подобных нет понятия абсолютного пути — .path бросает
    NotImplementedError/ValueError). Раньше это исключение попадало в общий
    try/except ниже и тихо прерывало весь обработчик ДО удаления файла —
    на нелокальном хранилище файл вообще не удалялся бы. Поэтому .path
    получаем отдельно и необязательно: сам файл удаляем всегда (это уже
    идёт через Storage API и от бэкенда не зависит), а уборку пустых папок
    делаем только если путь удалось получить.
    """
    if not instance.file:
        return
    try:
        file_path = instance.file.path
    except (NotImplementedError, ValueError):
        file_path = None

    try:
        instance.file.delete(save=False)
    except Exception:
        pass

    if file_path:
        try:
            _remove_empty_dirs(os.path.dirname(file_path))
        except Exception:
            pass
