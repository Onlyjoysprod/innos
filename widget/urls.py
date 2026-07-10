# widget/urls.py

from django.urls import path
from . import views

urlpatterns = [
    path('<str:public_key>/hotels/', views.WidgetHotelListView.as_view(), name='widget-hotels'),
    path('<str:public_key>/units/', views.WidgetUnitListView.as_view(), name='widget-units'),
    path('<str:public_key>/units/<int:unit_id>/', views.WidgetUnitDetailView.as_view(), name='widget-unit-detail'),
    path('<str:public_key>/bookings/', views.WidgetBookingCreateView.as_view(), name='widget-booking-create'),
    path('<str:public_key>/bookings/<int:pk>/', views.WidgetBookingDetailView.as_view(), name='widget-booking-detail'),
    path('<str:public_key>/bookings/<int:pk>/pay/', views.WidgetBookingPayView.as_view(), name='widget-booking-pay'),
]
