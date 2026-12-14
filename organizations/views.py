import logging

from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from config.email import send_invitation_email

from .models import Invitation, Organization, OrganizationMember, OrganizationRole
from .serializers import (
    InvitationCreateSerializer,
    InvitationSerializer,
    OrganizationMemberSerializer,
    OrganizationSerializer,
)

logger = logging.getLogger(__name__)
INVITE_MANAGER_ROLES = {OrganizationRole.ADMIN, OrganizationRole.MANAGER}


def get_org_and_membership(slug, user):
    """
    Fetch an Organization by slug and verify the user belongs to it.
    Returns (org, membership, error_response).
    """
    organization = get_object_or_404(Organization, slug=slug)
    membership = OrganizationMember.objects.filter(
        organization=organization,
        user=user,
    ).first()

    if not membership:
        return None, None, Response(
            {'detail': 'You do not belong to this organization.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return organization, membership, None


def get_pending_invite_for_user(token, user):
    """
    Validate that an invitation exists, belongs to the current user's email,
    is still PENDING, and has not expired.
    Returns (invite, error_response).
    """
    invite = get_object_or_404(
        Invitation.objects.select_related('organization'),
        token=token,
    )

    if invite.email.lower() != user.email.lower():
        return None, Response(
            {'detail': 'This invitation was sent to a different email address.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    if invite.status != Invitation.Status.PENDING:
        return None, Response(
            {'detail': f'This invitation has already been {invite.status.lower()}.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if invite.expires_at <= timezone.now():
        invite.status = Invitation.Status.EXPIRED
        invite.save(update_fields=['status'])
        return None, Response(
            {'detail': 'This invitation has expired.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    return invite, None


class OrganizationListCreateView(APIView):
    """
    GET:  List all organizations the logged-in user belongs to.
    POST: Create a new organization (auto-adds creator as Admin).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        organizations = request.user.organizations.all()
        serializer = OrganizationSerializer(
            organizations,
            many=True,
            context={'request': request},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request):
        serializer = OrganizationSerializer(
            data=request.data,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        organization = serializer.save()
        read_data = OrganizationSerializer(organization, context={'request': request}).data
        return Response(read_data, status=status.HTTP_201_CREATED)


class OrganizationDetailView(APIView):
    """
    GET: Retrieve details for a single organization the user belongs to.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug):
        organization, _, error = get_org_and_membership(slug, request.user)
        if error:
            return error
        serializer = OrganizationSerializer(organization, context={'request': request})
        return Response(serializer.data, status=status.HTTP_200_OK)


def build_member_stats(organization):
    """
    Compute per-user request & ticket counts inside an organization in 3 compact queries.
    """
    stats = {}

    def entry(user_id):
        return stats.setdefault(
            user_id,
            {
                'requests_created_count': 0,
                'requests_handled_count': 0,
                'active_requests_count': 0,
                'tickets_handled_count': 0,
                'active_tickets_count': 0,
            },
        )

    for row in organization.requests.values('created_by_id').annotate(total=Count('id')):
        entry(row['created_by_id'])['requests_created_count'] = row['total']

    for row in (
        organization.requests.filter(assigned_to__isnull=False)
        .values('assigned_to_id')
        .annotate(
            handled=Count('id', filter=Q(status='RESOLVED')),
            active=Count('id', filter=Q(status__in=['OPEN', 'IN_PROGRESS'])),
        )
    ):
        user_stats = entry(row['assigned_to_id'])
        user_stats['requests_handled_count'] = row['handled']
        user_stats['active_requests_count'] = row['active']

    for row in (
        organization.tickets.filter(assigned_to__isnull=False)
        .values('assigned_to_id')
        .annotate(
            handled=Count('id', filter=Q(status='RESOLVED')),
            active=Count('id', filter=Q(status__in=['OPEN', 'IN_PROGRESS'])),
        )
    ):
        user_stats = entry(row['assigned_to_id'])
        user_stats['tickets_handled_count'] = row['handled']
        user_stats['active_tickets_count'] = row['active']

    return stats


class OrganizationMemberListView(APIView):
    """
    GET: List all members inside an organization with request & ticket score metrics.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug):
        organization, _, error = get_org_and_membership(slug, request.user)
        if error:
            return error
        memberships = organization.memberships.select_related('user').order_by('joined_at')
        member_stats = build_member_stats(organization)
        serializer = OrganizationMemberSerializer(
            memberships,
            many=True,
            context={'member_stats': member_stats},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)


class MyInvitationListView(APIView):
    """
    GET: List active PENDING invitations addressed to the logged-in user's email.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        invites = Invitation.objects.select_related('organization', 'invited_by').filter(
            email__iexact=request.user.email,
            status=Invitation.Status.PENDING,
            expires_at__gt=timezone.now(),
        )
        serializer = InvitationSerializer(invites, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class OrganizationInvitationListCreateView(APIView):
    """
    GET:  List invitations sent by an organization (Admin/Manager only).
    POST: Send a new invitation by email (Admin/Manager only).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug):
        organization, membership, error = get_org_and_membership(slug, request.user)
        if error:
            return error

        if membership.role not in INVITE_MANAGER_ROLES:
            return Response(
                {'detail': 'Only Admins and Managers can view organization invitations.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        invites = organization.invitations.select_related('organization', 'invited_by')
        serializer = InvitationSerializer(invites, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def post(self, request, slug):
        organization, membership, error = get_org_and_membership(slug, request.user)
        if error:
            return error

        if membership.role not in INVITE_MANAGER_ROLES:
            return Response(
                {'detail': 'Only Admins and Managers can invite members.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        create_serializer = InvitationCreateSerializer(
            data=request.data,
            context={'request': request, 'organization': organization},
        )
        create_serializer.is_valid(raise_exception=True)
        invite = create_serializer.save()

        try:
            send_invitation_email(invite)
        except Exception as exc:
            logger.warning('Failed to send invitation email to %s: %s', invite.email, exc)

        return Response(InvitationSerializer(invite).data, status=status.HTTP_201_CREATED)


class AcceptInvitationView(APIView):
    """
    POST: Accept a pending invitation and atomically create OrganizationMember.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, token):
        invite, error = get_pending_invite_for_user(token, request.user)
        if error:
            return error

        with transaction.atomic():
            OrganizationMember.objects.get_or_create(
                organization=invite.organization,
                user=request.user,
                defaults={'role': invite.role},
            )
            invite.status = Invitation.Status.ACCEPTED
            invite.save(update_fields=['status'])

        org_data = OrganizationSerializer(invite.organization, context={'request': request}).data
        return Response(
            {
                'message': 'Invitation accepted.',
                'organization': org_data,
            },
            status=status.HTTP_200_OK,
        )


class DeclineInvitationView(APIView):
    """
    POST: Decline a pending invitation without joining the organization.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, token):
        invite, error = get_pending_invite_for_user(token, request.user)
        if error:
            return error

        invite.status = Invitation.Status.DECLINED
        invite.save(update_fields=['status'])
        return Response({'message': 'Invitation declined.'}, status=status.HTTP_200_OK)
