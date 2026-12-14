from django.urls import path

from .views import MyAssignedTicketListView, MySupportRequestListView

urlpatterns = [
    path('assigned/', MyAssignedTicketListView.as_view(), name='my-assigned-tickets'),
    path('requests/', MySupportRequestListView.as_view(), name='my-support-requests'),
]
