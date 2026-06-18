from django.contrib import admin
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from accounts.views import UserViewSet, TariffViewSet, TransactionViewSet, CustomTokenObtainPairView
from hotels.views import HotelViewSet, RoomViewSet, ServiceViewSet, RoomServiceViewSet
from core.views import PingViewSet

# Глобальный роутер для всех приложений
router = DefaultRouter()

# Accounts
router.register(r'users', UserViewSet)
router.register(r'tariffs', TariffViewSet)
router.register(r'transactions', TransactionViewSet, basename='transaction')

# Hotels
router.register(r'hotels', HotelViewSet)
router.register(r'rooms', RoomViewSet)
router.register(r'services', ServiceViewSet)
router.register(r'room-services', RoomServiceViewSet)

# Core (общие эндпоинты)
router.register(r'ping', PingViewSet, basename='ping')
router.register(r'utils', PingViewSet, basename='utils')

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/', include(router.urls)),
    
    # JWT endpoints
    path('api/token/', CustomTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('api/token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
]