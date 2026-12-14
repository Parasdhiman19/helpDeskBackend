from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from organizations.views import get_org_and_membership

from .models import ROLE_RANK, SupportRequest, Ticket
from .serializers import (
    SupportRequestCreateSerializer,
    SupportRequestSerializer,
    SupportRequestUpdateSerializer,
    TicketCommentSerializer,
    TicketCreateUpdateSerializer,
    TicketSerializer,
    is_operator_role,
)


def get_visible_request_roles(actor_role):
    """Return target roles visible as upward queues for a given actor role."""
    actor_rank = ROLE_RANK.get(actor_role, 0)
    return [role for role, rank in ROLE_RANK.items() if rank <= actor_rank]


def can_view_request(support_request, membership):
    """
    Visibility rules:
    - Creator or assigned teammate always has access.
    - Peer requests stay private to creator and assigned teammate.
    - Upward requests are visible to members of target_role and ranks above it.
    """
    user_id = membership.user_id
    if support_request.created_by_id == user_id or support_request.assigned_to_id == user_id:
        return True

    if support_request.is_peer:
        return False

    actor_rank = ROLE_RANK.get(membership.role, 0)
    target_rank = ROLE_RANK.get(support_request.target_role, 99)
    return actor_rank >= target_rank


def require_org_operator(slug, user):
    """
    Verify organization membership and ensure the user is Staff, Manager, or Admin.
    """
    organization, membership, error = get_org_and_membership(slug, user)
    if error:
        return None, None, error

    if not is_operator_role(membership.role):
        return None, None, Response(
            {'detail': 'Only Staff, Manager, or Admin members can manage tickets.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    return organization, membership, None


def get_scoped_request(slug, user, pk):
    """
    Fetch a SupportRequest inside an organization and enforce role visibility.
    """
    organization, membership, error = get_org_and_membership(slug, user)
    if error:
        return None, None, None, error

    support_request = get_object_or_404(
        SupportRequest.objects.select_related('organization', 'created_by', 'assigned_to'),
        organization=organization,
        pk=pk,
    )

    if not can_view_request(support_request, membership):
        return None, None, None, Response(
            {'detail': 'You do not have permission to view this request.'},
            status=status.HTTP_403_FORBIDDEN,
        )

    return organization, membership, support_request, None


def get_scoped_ticket(slug, user, pk):
    """
    Fetch a Ticket inside an organization for Staff, Manager, or Admin operators.
    """
    organization, membership, error = require_org_operator(slug, user)
    if error:
        return None, None, None, error

    ticket = get_object_or_404(
        Ticket.objects.select_related('organization', 'created_by', 'assigned_to'),
        organization=organization,
        pk=pk,
    )
    return organization, membership, ticket, None


class MyAssignedTicketListView(APIView):
    """
    GET: List all tickets assigned to the logged-in user across all orgs.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        tickets = Ticket.objects.filter(
            assigned_to=request.user,
            organization__members=request.user,
        ).select_related('organization', 'created_by', 'assigned_to')
        return Response(TicketSerializer(tickets, many=True).data, status=status.HTTP_200_OK)


class MySupportRequestListView(APIView):
    """
    GET: List requests raised by OR assigned to the logged-in user across all orgs.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        requests_qs = SupportRequest.objects.filter(
            Q(created_by=request.user) | Q(assigned_to=request.user),
            organization__members=request.user,
        ).select_related('organization', 'created_by', 'assigned_to')
        return Response(
            SupportRequestSerializer(requests_qs, many=True).data, status=status.HTTP_200_OK
        )


class OrgRequestListCreateView(APIView):
    """
    GET:  List visible requests inside an organization.
    POST: Create a new 1-rank-up or same-role peer request.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug):
        organization, membership, error = get_org_and_membership(slug, request.user)
        if error:
            return error

        visible_queue_roles = get_visible_request_roles(membership.role)

        requests_qs = organization.requests.select_related(
            'organization', 'created_by', 'assigned_to'
        ).filter(
            Q(created_by=request.user)
            | Q(assigned_to=request.user)
            | Q(is_peer=False, target_role__in=visible_queue_roles)
        )

        status_filter = request.query_params.get('status')
        if status_filter:
            requests_qs = requests_qs.filter(status=status_filter.upper())

        return Response(
            SupportRequestSerializer(requests_qs, many=True).data, status=status.HTTP_200_OK
        )

    def post(self, request, slug):
        organization, membership, error = get_org_and_membership(slug, request.user)
        if error:
            return error

        serializer = SupportRequestCreateSerializer(
            data=request.data,
            context={'request': request, 'organization': organization, 'membership': membership},
        )
        serializer.is_valid(raise_exception=True)
        support_request = serializer.save()
        return Response(
            SupportRequestSerializer(support_request).data,
            status=status.HTTP_201_CREATED,
        )


class OrgRequestDetailView(APIView):
    """
    GET / PATCH: Read or update status/assignee on a visible SupportRequest.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug, pk):
        _, _, support_request, error = get_scoped_request(slug, request.user, pk)
        if error:
            return error

        return Response(SupportRequestSerializer(support_request).data, status=status.HTTP_200_OK)

    def patch(self, request, slug, pk):
        organization, membership, support_request, error = get_scoped_request(
            slug, request.user, pk
        )
        if error:
            return error

        is_assignee = support_request.assigned_to_id == request.user.id
        is_higher_rank = ROLE_RANK[membership.role] > ROLE_RANK[support_request.target_role]
        if not (is_assignee or is_higher_rank):
            return Response(
                {'detail': 'Only the assigned owner or a higher rank can update this request.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        serializer = SupportRequestUpdateSerializer(
            instance=support_request,
            data=request.data,
            partial=True,
            context={
                'request': request,
                'organization': organization,
                'membership': membership,
            },
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return Response(SupportRequestSerializer(updated).data, status=status.HTTP_200_OK)


class OrgRequestClaimView(APIView):
    """
    POST: Atomically claim an unclaimed upward SupportRequest belonging to your role queue.
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, slug, pk):
        _, membership, support_request, error = get_scoped_request(slug, request.user, pk)
        if error:
            return error

        if support_request.is_peer:
            return Response(
                {'detail': 'Peer requests are assigned directly and cannot be claimed.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if membership.role != support_request.target_role:
            return Response(
                {'detail': f'Only {support_request.get_target_role_display()} members can claim this request.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        if support_request.status in {
            SupportRequest.Status.RESOLVED,
            SupportRequest.Status.DECLINED,
        }:
            return Response(
                {'detail': 'Closed requests cannot be claimed.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            claimed = SupportRequest.objects.filter(
                pk=support_request.pk,
                assigned_to__isnull=True,
            ).update(
                assigned_to=request.user,
                status=SupportRequest.Status.IN_PROGRESS,
            )

        if claimed == 0:
            return Response(
                {'detail': 'This request has already been claimed by another teammate.'},
                status=status.HTTP_409_CONFLICT,
            )

        support_request.refresh_from_db()
        return Response(SupportRequestSerializer(support_request).data, status=status.HTTP_200_OK)


class OrgRequestCommentListCreateView(APIView):
    """
    GET / POST: List or add comments on a SupportRequest.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug, pk):
        _, _, support_request, error = get_scoped_request(slug, request.user, pk)
        if error:
            return error

        comments = support_request.comments.select_related('author')
        return Response(
            TicketCommentSerializer(comments, many=True).data, status=status.HTTP_200_OK
        )

    def post(self, request, slug, pk):
        _, _, support_request, error = get_scoped_request(slug, request.user, pk)
        if error:
            return error

        serializer = TicketCommentSerializer(
            data=request.data,
            context={'request': request, 'support_request': support_request},
        )
        serializer.is_valid(raise_exception=True)
        comment = serializer.save()
        return Response(TicketCommentSerializer(comment).data, status=status.HTTP_201_CREATED)


class OrgTicketListCreateView(APIView):
    """
    GET:  List Tickets inside an organization (Staff+ only).
    POST: Create a Ticket (Staff+ only).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug):
        organization, _, error = require_org_operator(slug, request.user)
        if error:
            return error

        tickets = organization.tickets.select_related('organization', 'created_by', 'assigned_to')

        assigned_filter = request.query_params.get('assigned')
        if assigned_filter == 'me':
            tickets = tickets.filter(assigned_to=request.user)
        elif assigned_filter == 'unassigned':
            tickets = tickets.filter(assigned_to__isnull=True)

        status_filter = request.query_params.get('status')
        if status_filter:
            tickets = tickets.filter(status=status_filter.upper())

        return Response(TicketSerializer(tickets, many=True).data, status=status.HTTP_200_OK)

    def post(self, request, slug):
        organization, membership, error = require_org_operator(slug, request.user)
        if error:
            return error

        serializer = TicketCreateUpdateSerializer(
            data=request.data,
            context={
                'request': request,
                'organization': organization,
                'membership': membership,
            },
        )
        serializer.is_valid(raise_exception=True)
        ticket = serializer.save()
        return Response(TicketSerializer(ticket).data, status=status.HTTP_201_CREATED)


class OrgTicketDetailView(APIView):
    """
    GET / PATCH: Read or update a Ticket inside an organization (Staff+ only).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug, pk):
        _, _, ticket, error = get_scoped_ticket(slug, request.user, pk)
        if error:
            return error

        return Response(TicketSerializer(ticket).data, status=status.HTTP_200_OK)

    def patch(self, request, slug, pk):
        organization, membership, ticket, error = get_scoped_ticket(slug, request.user, pk)
        if error:
            return error

        serializer = TicketCreateUpdateSerializer(
            instance=ticket,
            data=request.data,
            partial=True,
            context={
                'request': request,
                'organization': organization,
                'membership': membership,
            },
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return Response(TicketSerializer(updated).data, status=status.HTTP_200_OK)


class OrgTicketCommentListCreateView(APIView):
    """
    GET / POST: List or add comments on a Ticket (Staff+ only).
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, slug, pk):
        _, _, ticket, error = get_scoped_ticket(slug, request.user, pk)
        if error:
            return error

        comments = ticket.comments.select_related('author')
        return Response(
            TicketCommentSerializer(comments, many=True).data, status=status.HTTP_200_OK
        )

    def post(self, request, slug, pk):
        _, _, ticket, error = get_scoped_ticket(slug, request.user, pk)
        if error:
            return error

        serializer = TicketCommentSerializer(
            data=request.data,
            context={'request': request, 'ticket': ticket},
        )
        serializer.is_valid(raise_exception=True)
        comment = serializer.save()
        return Response(TicketCommentSerializer(comment).data, status=status.HTTP_201_CREATED)
