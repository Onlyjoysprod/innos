from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import SimpleTestCase

from .exceptions import exception_handler


class ExceptionHandlerFormatTests(SimpleTestCase):
    """
    django.core.exceptions.ValidationError, поднятая простой строкой (не
    словарём — как например в rateplans.models.RatePlanUnit.clean() или
    uploads.models.Upload.clean()), не должна превращаться в голый JSON-массив
    на верхнем уровне ответа — фронту нужен предсказуемый {"detail": [...]}.
    """

    def test_string_validation_error_wrapped_in_detail_dict(self):
        resp = exception_handler(DjangoValidationError('Единица принадлежит другому владельцу'), {})
        self.assertIsNotNone(resp)
        self.assertIsInstance(resp.data, dict)
        self.assertIn('detail', resp.data)
        self.assertEqual(list(resp.data['detail']), ['Единица принадлежит другому владельцу'])

    def test_dict_validation_error_still_keyed_by_field(self):
        resp = exception_handler(DjangoValidationError({'price': 'Обязательна для manual'}), {})
        self.assertIsNotNone(resp)
        self.assertIn('price', resp.data)
