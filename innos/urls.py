# innos/urls.py

from django.contrib import admin
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from accounts.views import UserViewSet, TariffViewSet, TransactionViewSet
from hotels.views import HotelViewSet, RoomViewSet, RoomPriceViewSet
from apartments.views import ApartmentViewSet, ApartmentPriceViewSet
from services.views import ServiceViewSet
from bookings.views import GuestViewSet, BookingViewSet
from uploads.views import UploadViewSet
from core.views import PingViewSet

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

# Bookings
router.register(r'guests', GuestViewSet)
router.register(r'bookings', BookingViewSet)

# Core
router.register(r'utils', PingViewSet, basename='utils')

# Uploads
router.register(r'uploads', UploadViewSet)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include(router.urls)),
    path('api/token/', TokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
]