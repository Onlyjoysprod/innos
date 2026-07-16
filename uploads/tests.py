import io
import shutil
import tempfile

from django.core.files.base import File
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.testing_utils import make_trial_tariff, create_active_user, make_test_image
from hotels.models import Hotel
from units.models import Unit
from uploads.models import Upload

MEDIA_ROOT = tempfile.mkdtemp(prefix='innos_uploads_tests_')


def auth_header(user):
    return f'Bearer {RefreshToken.for_user(user).access_token}'


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class UploadsTestCase(APITestCase):
    """Общий сетап: два независимых владельца с отелями и единицами (отельными и самостоятельными)."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def setUp(self):
        self.trial = make_trial_tariff()
        self.user = create_active_user('uploader', tariff=self.trial)
        self.other = create_active_user('other_owner', tariff=self.trial)

        self.hotel = Hotel.objects.create(user=self.user, name='H', address='A', city='C', country='C')
        self.unit = Unit.objects.create(hotel=self.hotel, name='R', adult_capacity=2)
        self.standalone_unit = Unit.objects.create(
            owner=self.user, name='Ap', adult_capacity=2, city='C', address='A', country='C'
        )

        self.other_hotel = Hotel.objects.create(user=self.other, name='OH', address='A', city='C', country='C')
        self.other_unit = Unit.objects.create(hotel=self.other_hotel, name='OR', adult_capacity=2)
        self.other_standalone_unit = Unit.objects.create(
            owner=self.other, name='OAp', adult_capacity=2, city='C', address='A', country='C'
        )

        self.client.credentials(HTTP_AUTHORIZATION=auth_header(self.user))

    def _image(self, name='test.png'):
        # File(...) даёт рабочий .size (нужен и для Upload.objects.create()
        # напрямую в тестах, а не только через multipart-запрос, где Django
        # сам оборачивает загруженный файл в UploadedFile с .size).
        return File(make_test_image(name), name=name)


class OwnershipRestrictionTests(UploadsTestCase):
    """Критический баг: FK на hotel/unit/category/user были никак не ограничены владельцем."""

    def test_cannot_attach_upload_to_foreign_hotel(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'hotel': self.other_hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('hotel', resp.data)
        self.assertEqual(Upload.objects.filter(hotel=self.other_hotel).count(), 0)

    def test_cannot_attach_upload_to_foreign_hotel_linked_unit(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'unit': self.other_unit.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('unit', resp.data)

    def test_cannot_attach_upload_to_foreign_standalone_unit(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'unit': self.other_standalone_unit.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('unit', resp.data)

    def test_cannot_set_avatar_for_another_user(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'user': self.other.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertIn('user', resp.data)

    def test_cannot_repoint_own_upload_to_foreign_hotel_via_patch(self):
        own = Upload.objects.create(hotel=self.hotel, file=self._image(), media_type='image')
        resp = self.client.patch(f'/api/v1/uploads/{own.id}/', data={'hotel': self.other_hotel.id}, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)
        own.refresh_from_db()
        self.assertEqual(own.hotel_id, self.hotel.id)

    def test_can_attach_to_own_hotel(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_superuser_not_restricted(self):
        """
        Суперпользователь может привязать загрузку к отелю любого владельца,
        но только явно указав его через X-Act-As-User — иначе поле hotel
        сериализатора ограничено пустым queryset (см. get_effective_owner).
        """
        admin = create_active_user('uploads_admin', tariff=self.trial, is_superuser=True, is_staff=True)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(admin))
        resp = self.client.post(
            '/api/v1/uploads/',
            data={'file': self._image(), 'media_type': 'image', 'hotel': self.other_hotel.id},
            format='multipart', HTTP_X_ACT_AS_USER=str(self.other.id),
        )
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_superuser_without_act_as_header_cannot_attach_to_any_hotel(self):
        admin = create_active_user('uploads_admin2', tariff=self.trial, is_superuser=True, is_staff=True)
        self.client.credentials(HTTP_AUTHORIZATION=auth_header(admin))
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'hotel': self.other_hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)


class PerObjectLimitTests(UploadsTestCase):
    """Лимит считается отдельно на каждый отель/единицу, не суммарно на пользователя."""

    def test_limit_is_per_hotel_not_per_user(self):
        second_hotel = Hotel.objects.create(user=self.user, name='H2', address='A', city='C', country='C')
        for _ in range(Upload.MAX_UPLOADS_PER_OBJECT):
            Upload.objects.create(hotel=self.hotel, file=self._image(), media_type='image')

        # Первый отель уже на лимите — 11-й файл должен быть отклонён
        with self.assertRaises(Exception):
            Upload.objects.create(hotel=self.hotel, file=self._image(), media_type='image')

        # Второй отель того же пользователя не пострадал от лимита первого
        upload = Upload.objects.create(hotel=second_hotel, file=self._image(), media_type='image')
        self.assertIsNotNone(upload.pk)

    def test_unit_limit_independent_of_other_unit(self):
        other_unit_same_hotel = Unit.objects.create(hotel=self.hotel, name='R2', adult_capacity=2)
        for _ in range(Upload.MAX_UPLOADS_PER_OBJECT):
            Upload.objects.create(unit=self.unit, file=self._image(), media_type='image')

        with self.assertRaises(Exception):
            Upload.objects.create(unit=self.unit, file=self._image(), media_type='image')

        upload = Upload.objects.create(unit=other_unit_same_hotel, file=self._image(), media_type='image')
        self.assertIsNotNone(upload.pk)

    def test_standalone_unit_limit(self):
        for _ in range(Upload.MAX_UPLOADS_PER_OBJECT):
            Upload.objects.create(unit=self.standalone_unit, file=self._image(), media_type='image')
        with self.assertRaises(Exception):
            Upload.objects.create(unit=self.standalone_unit, file=self._image(), media_type='image')

    def test_avatar_limit_is_one(self):
        Upload.objects.create(user=self.user, file=self._image(), media_type='image')
        with self.assertRaises(Exception):
            Upload.objects.create(user=self.user, file=self._image('second.png'), media_type='image')

    def test_bulk_media_endpoint_rejects_batch_exceeding_limit(self):
        files = [self._image(f'f{i}.png') for i in range(Upload.MAX_UPLOADS_PER_OBJECT + 1)]
        resp = self.client.post(
            f'/api/v1/hotels/{self.hotel.id}/media/',
            data={'file': files, 'metadata': '[]'},
            format='multipart',
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(self.hotel.uploads.count(), 0)


class LogoTests(UploadsTestCase):
    def test_logo_on_hotel_accepted_and_exposed_via_logo_url(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'hotel': self.hotel.id, 'is_logo': 'true',
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)
        self.hotel.refresh_from_db()
        self.assertIsNotNone(self.hotel.logo_url)

    def test_second_logo_on_same_hotel_rejected(self):
        Upload.objects.create(hotel=self.hotel, file=self._image(), media_type='image', is_logo=True)
        with self.assertRaises(Exception):
            Upload.objects.create(hotel=self.hotel, file=self._image('l2.png'), media_type='image', is_logo=True)

    def test_logo_rejected_for_hotel_linked_unit(self):
        with self.assertRaises(Exception):
            Upload.objects.create(unit=self.unit, file=self._image(), media_type='image', is_logo=True)

    def test_logo_accepted_for_standalone_unit(self):
        upload = Upload.objects.create(unit=self.standalone_unit, file=self._image(), media_type='image', is_logo=True)
        self.assertIsNotNone(upload.pk)


class ValidationTests(UploadsTestCase):
    def test_svg_rejected_as_image(self):
        svg = io.BytesIO(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
        svg.name = 'evil.svg'
        resp = self.client.post('/api/v1/uploads/', data={
            'file': svg, 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_renamed_non_image_rejected_by_content_check(self):
        """Расширение .png, но содержимое не является настоящим изображением."""
        fake = io.BytesIO(b'#!/bin/sh\necho not an image\n')
        fake.name = 'fake.png'
        resp = self.client.post('/api/v1/uploads/', data={
            'file': fake, 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(self.hotel.uploads.count(), 0)

    def test_oversized_image_rejected(self):
        big = io.BytesIO(b'0' * (Upload.MAX_FILE_SIZE_MB['image'] * 1024 * 1024 + 1))
        big.name = 'big.jpg'
        resp = self.client.post('/api/v1/uploads/', data={
            'file': big, 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_video_not_allowed_for_hotel(self):
        video = io.BytesIO(b'0' * 100)
        video.name = 'v.mp4'
        resp = self.client.post('/api/v1/uploads/', data={
            'file': video, 'media_type': 'video', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_video_allowed_for_unit(self):
        video = io.BytesIO(b'0' * 100)
        video.name = 'v.mp4'
        resp = self.client.post('/api/v1/uploads/', data={
            'file': video, 'media_type': 'video', 'unit': self.unit.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)

    def test_valid_image_accepted_for_hotel(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image(), 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)


class DeleteCleanupTests(UploadsTestCase):
    def test_delete_removes_file_from_storage(self):
        upload = Upload.objects.create(hotel=self.hotel, file=self._image(), media_type='image')
        file_path = upload.file.path
        self.assertTrue(__import__('os').path.exists(file_path))

        upload.delete()
        self.assertFalse(__import__('os').path.exists(file_path))

    def test_bulk_queryset_delete_also_removes_file(self):
        """QuerySet.delete() не вызывает Upload.delete(), но должен чистить файл через сигнал."""
        upload = Upload.objects.create(hotel=self.hotel, file=self._image(), media_type='image')
        file_path = upload.file.path

        Upload.objects.filter(hotel=self.hotel).delete()
        self.assertFalse(__import__('os').path.exists(file_path))

    def test_avatar_path_uses_real_user_id(self):
        upload = Upload.objects.create(user=self.user, file=self._image(), media_type='image')
        self.assertIn(f'users/{self.user.id}/avatars/{self.user.id}/', upload.file.name.replace('\\', '/'))


class UploadLimitsEndpointTests(UploadsTestCase):
    def test_limits_match_model_constants(self):
        resp = self.client.get('/api/v1/uploads/limits/')
        self.assertEqual(resp.status_code, 200, resp.data)
        self.assertEqual(resp.data['allowed_extensions'], Upload.ALLOWED_EXTENSIONS)
        self.assertEqual(resp.data['max_file_size_mb'], Upload.MAX_FILE_SIZE_MB)
        self.assertEqual(resp.data['max_uploads_per_object'], Upload.MAX_UPLOADS_PER_OBJECT)
        self.assertEqual(resp.data['max_avatar_per_user'], Upload.MAX_AVATAR_PER_USER)
        self.assertEqual(resp.data['max_logo_per_object'], Upload.MAX_LOGO_PER_OBJECT)


class ImageOptimizationTests(UploadsTestCase):
    def test_uploaded_image_converted_to_webp(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image('photo.png'), 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)
        upload = Upload.objects.get(pk=resp.data['id'])
        self.assertTrue(upload.file.name.endswith('.webp'), upload.file.name)
        upload.file.seek(0)
        self.assertEqual(Image.open(upload.file).format, 'WEBP')

    def test_large_image_is_resized_down(self):
        big = make_test_image('big.jpg', fmt='JPEG', size=(3000, 1500))
        resp = self.client.post('/api/v1/uploads/', data={
            'file': big, 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)
        upload = Upload.objects.get(pk=resp.data['id'])
        upload.file.seek(0)
        image = Image.open(upload.file)
        self.assertLessEqual(max(image.size), Upload.MAX_IMAGE_DIMENSION)
        # Пропорции сохранены (3000x1500 = 2:1)
        self.assertAlmostEqual(image.size[0] / image.size[1], 2.0, places=2)

    def test_animated_gif_kept_as_is(self):
        frame1 = Image.new('RGB', (4, 4), color=(255, 0, 0))
        frame2 = Image.new('RGB', (4, 4), color=(0, 255, 0))
        buf = io.BytesIO()
        frame1.save(buf, format='GIF', save_all=True, append_images=[frame2])
        buf.seek(0)
        buf.name = 'anim.gif'
        resp = self.client.post('/api/v1/uploads/', data={
            'file': buf, 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        self.assertEqual(resp.status_code, 201, resp.data)
        upload = Upload.objects.get(pk=resp.data['id'])
        self.assertTrue(upload.file.name.endswith('.gif'), upload.file.name)

    def test_metadata_only_patch_does_not_reencode_file(self):
        resp = self.client.post('/api/v1/uploads/', data={
            'file': self._image('photo.png'), 'media_type': 'image', 'hotel': self.hotel.id,
        }, format='multipart')
        upload = Upload.objects.get(pk=resp.data['id'])
        original_name = upload.file.name

        patch_resp = self.client.patch(
            f'/api/v1/uploads/{upload.id}/', data={'alt_text': 'new alt'}, format='json'
        )
        self.assertEqual(patch_resp.status_code, 200, patch_resp.data)
        upload.refresh_from_db()
        self.assertEqual(upload.file.name, original_name)
