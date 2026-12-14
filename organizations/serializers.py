from django.db import transaction
from django.utils import timezone
from django.utils.text import slugify
from rest_framework import serializers

from .models import Invitation, Organization, OrganizationMember, OrganizationRole


class OrganizationSerializer(serializers.ModelSerializer):
    """
    Turns Organization models into JSON (for listing) and creates new ones (POST).
    """

    # SerializerMethodField tells DRF: "Call get_<field_name>(self, org) to compute this value."
    role = serializers.SerializerMethodField()
    members_count = serializers.SerializerMethodField()
    open_tickets_count = serializers.SerializerMethodField()

    class Meta:
        model = Organization
        fields = (
            'id',
            'name',
            'slug',
            'support_email',
            'description',
            'role',
            'members_count',
            'open_tickets_count',
            'created_at',
        )
        # Users cannot send fake values for these fields when creating an org
        read_only_fields = ('id', 'role', 'members_count', 'open_tickets_count', 'created_at')

    def get_role(self, org):
        """Return the logged-in user's role in this organization (e.g. 'Admin')."""
        request = self.context.get('request')
        if not request or not request.user.is_authenticated:
            return None

        membership = org.memberships.filter(user=request.user).first()
        if not membership:
            return None

        # get_role_display() converts 'ADMIN' -> 'Admin'
        return membership.get_role_display()

    def get_members_count(self, org):
        """Return total number of members belonging to this organization."""
        return org.memberships.count()

    def get_open_tickets_count(self, org):
        """Return active (non-resolved) tickets belonging to this organization."""
        return org.tickets.exclude(status='RESOLVED').count()

    def validate_name(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('Organization name cannot be blank.')
        return cleaned

    def validate_slug(self, value):
        cleaned = slugify(value)
        if not cleaned:
            return ''
        if Organization.objects.filter(slug=cleaned).exists():
            raise serializers.ValidationError('This workspace URL is already taken.')
        return cleaned

    # @transaction.atomic ensures both database saves succeed together or both cancel on error
    @transaction.atomic
    def create(self, validated_data):
        current_user = self.context['request'].user

        organization = Organization.objects.create(
            created_by=current_user,
            **validated_data,
        )

        # Automatically make the creator the Admin of their new organization
        OrganizationMember.objects.create(
            organization=organization,
            user=current_user,
            role=OrganizationRole.ADMIN,
        )
        return organization


class OrganizationMemberSerializer(serializers.ModelSerializer):
    """
    Lists members inside an organization along with their request/ticket workload & handled scores.
    """

    user_id = serializers.IntegerField(source='user.id', read_only=True)
    email = serializers.EmailField(source='user.email', read_only=True)
    full_name = serializers.CharField(source='user.full_name', read_only=True)
    role_display = serializers.CharField(source='get_role_display', read_only=True)
    requests_created_count = serializers.SerializerMethodField()
    requests_handled_count = serializers.SerializerMethodField()
    active_requests_count = serializers.SerializerMethodField()
    tickets_handled_count = serializers.SerializerMethodField()
    active_tickets_count = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationMember
        fields = (
            'id',
            'user_id',
            'email',
            'full_name',
            'role',
            'role_display',
            'requests_created_count',
            'requests_handled_count',
            'active_requests_count',
            'tickets_handled_count',
            'active_tickets_count',
            'joined_at',
        )
        read_only_fields = fields

    def _get_stat(self, member, key):
        return self.context.get('member_stats', {}).get(member.user_id, {}).get(key, 0)

    def get_requests_created_count(self, member):
        return self._get_stat(member, 'requests_created_count')

    def get_requests_handled_count(self, member):
        return self._get_stat(member, 'requests_handled_count')

    def get_active_requests_count(self, member):
        return self._get_stat(member, 'active_requests_count')

    def get_tickets_handled_count(self, member):
        return self._get_stat(member, 'tickets_handled_count')

    def get_active_tickets_count(self, member):
        return self._get_stat(member, 'active_tickets_count')


class InvitationSerializer(serializers.ModelSerializer):
    """
    Formats invitations for reading (e.g. inside the Notifications dropdown).
    """

    organization_id = serializers.IntegerField(source='organization.id', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    organization_slug = serializers.CharField(source='organization.slug', read_only=True)
    role_display = serializers.CharField(source='get_role_display', read_only=True)
    invited_by_email = serializers.EmailField(
        source='invited_by.email', read_only=True, allow_null=True
    )

    class Meta:
        model = Invitation
        fields = (
            'id',
            'token',
            'organization_id',
            'organization_name',
            'organization_slug',
            'email',
            'role',
            'role_display',
            'status',
            'invited_by_email',
            'expires_at',
            'created_at',
        )


class InvitationCreateSerializer(serializers.ModelSerializer):
    """
    Validates and creates a new invitation when a manager/admin invites someone by email.
    """

    class Meta:
        model = Invitation
        fields = ('email', 'role')

    def validate_email(self, value):
        email = value.strip().lower()
        organization = self.context['organization']

        # 1. Stop if this person is already inside the organization
        already_member = OrganizationMember.objects.filter(
            organization=organization,
            user__email__iexact=email,
        ).exists()
        if already_member:
            raise serializers.ValidationError('This user is already a member of this organization.')

        # 2. Check if there is already a pending invite for this email
        pending_invite = Invitation.objects.filter(
            organization=organization,
            email__iexact=email,
            status=Invitation.Status.PENDING,
        ).first()

        if pending_invite:
            # If the old invite already expired, mark it EXPIRED so we can send a fresh one
            if pending_invite.expires_at <= timezone.now():
                pending_invite.status = Invitation.Status.EXPIRED
                pending_invite.save(update_fields=['status'])
            else:
                raise serializers.ValidationError('A pending invitation already exists for this email.')

        return email

    def create(self, validated_data):
        return Invitation.objects.create(
            organization=self.context['organization'],
            invited_by=self.context['request'].user,
            **validated_data,
        )
