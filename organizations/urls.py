from django.urls import path
from tickets.views import (
    OrgRequestClaimView,
    OrgRequestCommentListCreateView,
    OrgRequestDetailView,
    OrgRequestListCreateView,
    OrgTicketCommentListCreateView,
    OrgTicketDetailView,
    OrgTicketListCreateView,
)
from .views import (
    AcceptInvitationView,
    DeclineInvitationView,
    MyInvitationListView,
    OrganizationDetailView,
    OrganizationInvitationListCreateView,
    OrganizationListCreateView,
    OrganizationMemberListView,
)

urlpatterns = [
    path('', OrganizationListCreateView.as_view(), name='organization-list-create'),
    path('invitations/', MyInvitationListView.as_view(), name='my-invitations'),
    path('invitations/<uuid:token>/accept/', AcceptInvitationView.as_view(), name='accept-invitation'),
    path('invitations/<uuid:token>/decline/', DeclineInvitationView.as_view(), name='decline-invitation'),
    path('<slug:slug>/', OrganizationDetailView.as_view(), name='organization-detail'),
    path('<slug:slug>/members/', OrganizationMemberListView.as_view(), name='organization-members'),
    path('<slug:slug>/invitations/', OrganizationInvitationListCreateView.as_view(), name='organization-invitations'),
    path('<slug:slug>/requests/', OrgRequestListCreateView.as_view(), name='organization-requests'),
    path('<slug:slug>/requests/<int:pk>/', OrgRequestDetailView.as_view(), name='organization-request-detail'),
    path('<slug:slug>/requests/<int:pk>/claim/', OrgRequestClaimView.as_view(), name='organization-request-claim'),
    path('<slug:slug>/requests/<int:pk>/comments/', OrgRequestCommentListCreateView.as_view(), name='organization-request-comments'),
    path('<slug:slug>/tickets/', OrgTicketListCreateView.as_view(), name='organization-tickets'),
    path('<slug:slug>/tickets/<int:pk>/', OrgTicketDetailView.as_view(), name='organization-ticket-detail'),
    path('<slug:slug>/tickets/<int:pk>/comments/', OrgTicketCommentListCreateView.as_view(), name='organization-ticket-comments'),
]
