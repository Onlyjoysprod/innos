from django.contrib import admin
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from accounts.views import UserViewSet, TariffViewSet, TransactionViewSet
from hotels.views import HotelViewSet, RoomViewSet, RoomPriceViewSet
from apartments.views import ApartmentViewSet, ApartmentPriceViewSet
from services.views import ServiceViewSet
from core.views import PingViewSet

from django.conf import settings
from django.conf.urls.static import static

router = DefaultRouter()

# Accounts
router.register(r'users', UserViewSet)
router.register(r'tariffs', TariffViewSet)
router.register(r'transactions', TransactionViewSet, basename='transaction')

# Hotels
router.register(r'hotels', HotelViewSet)
router.register(r'rooms', RoomViewSet)
router.register(r'room-prices', RoomPriceViewSet)

# Apartments
router.register(r'apartments', ApartmentViewSet)
router.register(r'apartment-prices', ApartmentPriceViewSet)

# Services
router.register(r'services', ServiceViewSet)

# Core
router.register(r'utils', PingViewSet, basename='utils')

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include(router.urls)),
    path('api/token/', TokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
]

# Добавляем медиа-URL только в режиме разработки
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)