from django.urls import path, include
from rest_framework.routers import DefaultRouter
from .views import PingViewSet

router = DefaultRouter()
router.register(r'', PingViewSet, basename='ping')

urlpatterns = [
    path('', include(router.urls)),
]