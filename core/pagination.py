# core/pagination.py

from rest_framework.pagination import PageNumberPagination


class ConfigurablePageSizePagination(PageNumberPagination):
    """
    Как дефолтная пагинация проекта (PAGE_SIZE=20), но позволяет клиенту
    запросить больше через ?page_size=N — вплоть до max_page_size. Нужно
    вьюсетам, у которых иногда требуется получить весь список одним
    запросом (например резолвинг unit_ids в объекты для отображения без
    постраничного перебора).
    """
    page_size_query_param = 'page_size'
    max_page_size = 200
