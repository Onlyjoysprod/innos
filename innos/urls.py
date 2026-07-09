# innos/urls.py

from django.contrib import admin
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView, SpectacularRedocView

from accounts.views import (UserViewSet, TariffViewSet, TransactionViewSet, RegisterView, ConfirmEmailView,
                            PasswordResetRequestView, PasswordResetConfirmView, CustomTokenObtainPairView,
                            LogoutView, ResendConfirmationView)
from hotels.views import HotelViewSet, RoomViewSet, RoomPriceViewSet
from apartments.views import ApartmentViewSet, ApartmentPriceViewSet
from services.views import ServiceViewSet
from bookings.views import GuestViewSet, BookingViewSet
from uploads.views import UploadViewSet
from core.views import PingViewSet
from dashboard.views import DashboardViewSet
from payments.views import PaymentViewSet, PaymentProviderViewSet
from payments.webhooks import payment_webhook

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

# Dashboard
router.register(r'dashboard', DashboardViewSet, basename='dashboard')

# Payments
router.register(r'payments', PaymentViewSet, basename='payment')
router.register(r'payment-providers', PaymentProviderViewSet, basename='payment-provider')

# Версионированное API. Схема/докс/админка/вебхук провайдера намеренно
# остаются вне /v1/ — это инфраструктурные пути, не часть версии бизнес-API
# (вебхук настраивается один раз у провайдера и не должен меняться от
# версии к версии; схема/докс показывают всё, что реально задеплоено).
v1_patterns = [
    path('', include(router.urls)),
    path('token/', CustomTokenObtainPairView.as_view(), name='token_obtain_pair'),
    path('token/refresh/', TokenRefreshView.as_view(), name='token_refresh'),
    path('logout/', LogoutView.as_view(), name='logout'),
    # Регистрация
    path('register/', RegisterView.as_view(), name='register'),
    path('confirm-email/<uuid:token>/', ConfirmEmailView.as_view(), name='confirm-email'),
    path('resend-confirmation/', ResendConfirmationView.as_view(), name='resend-confirmation'),
    # Восстановление пароля
    path('password-reset/', PasswordResetRequestView.as_view(), name='password-reset'),
    # GET-проверка токена (со ссылкой из письма)
    path('password-reset/confirm/<str:uidb64>/<str:token>/', PasswordResetConfirmView.as_view(),
         name='password-reset-confirm'),
    # POST-установка нового пароля (без параметров в URL)
    path('password-reset/confirm/', PasswordResetConfirmView.as_view(), name='password-reset-confirm-post'),
]

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/schema/', SpectacularAPIView.as_view(), name='schema'),
    path('api/docs/', SpectacularSwaggerView.as_view(url_name='schema'), name='swagger-ui'),
    path('api/redoc/', SpectacularRedocView.as_view(url_name='schema'), name='redoc'),
    path('api/payments/webhook/<slug:provider_slug>/', payment_webhook, name='payment-webhook'),
    path('api/v1/', include(v1_patterns)),
]
