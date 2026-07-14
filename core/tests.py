from django.core.exceptions import ValidationError as DjangoValidationError
from django.test import SimpleTestCase, TestCase, override_settings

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


@override_settings(CORS_ALLOW_ALL_ORIGINS=False, CORS_ALLOWED_ORIGINS=['https://admin.example.com'])
class WidgetCorsTests(TestCase):
    """
    /api/widget/ должен оставаться открытым для любого источника даже
    когда основной API на проде сужен до домена React-админки — виджет по
    смыслу встраивается на произвольных сторонних сайтах отелей.
    """

    def test_widget_endpoint_allows_any_origin(self):
        resp = self.client.get(
            '/api/widget/nonexistent-key/hotels/', HTTP_ORIGIN='https://some-hotel-site.example'
        )
        self.assertEqual(resp['Access-Control-Allow-Origin'], '*')

    def test_widget_preflight_allows_any_origin(self):
        resp = self.client.options(
            '/api/widget/nonexistent-key/bookings/',
            HTTP_ORIGIN='https://some-hotel-site.example',
            HTTP_ACCESS_CONTROL_REQUEST_METHOD='POST',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp['Access-Control-Allow-Origin'], '*')

    def test_main_api_still_restricted_to_configured_origin(self):
        resp = self.client.get('/api/v1/utils/ping/', HTTP_ORIGIN='https://some-hotel-site.example')
        self.assertNotIn('Access-Control-Allow-Origin', resp)

    def test_main_api_allows_configured_origin(self):
        resp = self.client.get('/api/v1/utils/ping/', HTTP_ORIGIN='https://admin.example.com')
        self.assertEqual(resp['Access-Control-Allow-Origin'], 'https://admin.example.com')
