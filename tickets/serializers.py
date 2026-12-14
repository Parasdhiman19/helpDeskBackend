from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework import serializers

from organizations.models import OrganizationMember, OrganizationRole

from .models import NEXT_ROLE, ROLE_RANK, SupportRequest, Ticket, TicketComment

User = get_user_model()


def has_min_role(role, required_role):
    """Return True when role rank meets or exceeds required_role."""
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(required_role, 99)


def is_operator_role(role):
    """Only Staff, Manager, and Admin can create, assign, or work Tickets."""
    return has_min_role(role, OrganizationRole.STAFF)


def validate_ticket_assignee(organization, actor_role, assignee):
    """
    Ensure ticket assignee belongs to the organization, holds Staff+ authority,
    and does not outrank the actor (e.g. Manager cannot assign a Ticket to Admin).
    """
    if assignee is None:
        return None

    target_membership = OrganizationMember.objects.filter(
        organization=organization,
        user=assignee,
    ).first()

    if not target_membership:
        raise serializers.ValidationError('Assigned user is not a member of this organization.')

    if not is_operator_role(target_membership.role):
        raise serializers.ValidationError(
            'Tickets can only be assigned to Staff, Manager, or Admin members.'
        )

    if ROLE_RANK[target_membership.role] > ROLE_RANK[actor_role]:
        raise serializers.ValidationError(
            f'You cannot assign a ticket upward to a {target_membership.get_role_display()}.'
        )

    return assignee


class TicketCommentSerializer(serializers.ModelSerializer):
    """
    Serializes discussion comments on either a Ticket or a SupportRequest.
    """

    author_id = serializers.IntegerField(source='author.id', read_only=True)
    author_name = serializers.CharField(source='author.full_name', read_only=True)
    author_email = serializers.EmailField(source='author.email', read_only=True)

    class Meta:
        model = TicketComment
        fields = ('id', 'author_id', 'author_name', 'author_email', 'body', 'created_at')
        read_only_fields = ('id', 'author_id', 'author_name', 'author_email', 'created_at')

    def validate_body(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('Comment body cannot be blank.')
        return cleaned

    def create(self, validated_data):
        return TicketComment.objects.create(
            author=self.context['request'].user,
            ticket=self.context.get('ticket'),
            request=self.context.get('support_request'),
            **validated_data,
        )


class SupportRequestSerializer(serializers.ModelSerializer):
    """
    Read serializer for SupportRequest listings and details.
    """

    organization_name = serializers.CharField(source='organization.name', read_only=True)
    organization_slug = serializers.CharField(source='organization.slug', read_only=True)
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    priority_display = serializers.CharField(source='get_priority_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    target_role_display = serializers.CharField(source='get_target_role_display', read_only=True)
    created_by_id = serializers.IntegerField(source='created_by.id', read_only=True)
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    created_by_email = serializers.EmailField(source='created_by.email', read_only=True)
    assigned_to_id = serializers.IntegerField(
        source='assigned_to.id', read_only=True, allow_null=True
    )
    assigned_to_name = serializers.CharField(
        source='assigned_to.full_name', read_only=True, allow_null=True
    )
    assigned_to_email = serializers.EmailField(
        source='assigned_to.email', read_only=True, allow_null=True
    )
    comments_count = serializers.SerializerMethodField()

    class Meta:
        model = SupportRequest
        fields = (
            'id',
            'code',
            'organization',
            'organization_name',
            'organization_slug',
            'title',
            'description',
            'category',
            'category_display',
            'priority',
            'priority_display',
            'status',
            'status_display',
            'target_role',
            'target_role_display',
            'is_peer',
            'created_by_id',
            'created_by_name',
            'created_by_email',
            'assigned_to_id',
            'assigned_to_name',
            'assigned_to_email',
            'comments_count',
            'resolved_at',
            'created_at',
            'updated_at',
        )

    def get_comments_count(self, obj):
        return obj.comments.count()


class SupportRequestCreateSerializer(serializers.ModelSerializer):
    """
    Validates creating a SupportRequest:
    - Upward (strict 1 rank up): Employee->Staff, Staff->Manager, Manager->Admin; enters unclaimed role queue.
    - Same-level (peer): must pick a specific teammate holding the exact same role.
    """

    target_role = serializers.ChoiceField(
        choices=OrganizationRole.choices,
        required=False,
    )
    assigned_to = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = SupportRequest
        fields = ('title', 'description', 'category', 'priority', 'target_role', 'assigned_to')

    def validate_title(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('Request title cannot be blank.')
        return cleaned

    def validate(self, attrs):
        actor = self.context['request'].user
        organization = self.context['organization']
        actor_role = self.context['membership'].role

        default_target = NEXT_ROLE.get(actor_role, actor_role)
        target_role = attrs.get('target_role') or default_target
        assignee = attrs.get('assigned_to')

        is_peer = target_role == actor_role
        expected_next = NEXT_ROLE.get(actor_role)

        if is_peer:
            if not assignee:
                raise serializers.ValidationError(
                    {'assigned_to': 'Please choose a specific teammate for a same-level request.'}
                )
            if assignee.id == actor.id:
                raise serializers.ValidationError(
                    {'assigned_to': 'You cannot send a peer request to yourself.'}
                )
            peer_membership = OrganizationMember.objects.filter(
                organization=organization,
                user=assignee,
            ).first()
            if not peer_membership or peer_membership.role != actor_role:
                actor_label = OrganizationRole(actor_role).label
                raise serializers.ValidationError(
                    {'assigned_to': f'Peer requests must be sent to another {actor_label} in this organization.'}
                )
        elif target_role == expected_next:
            if assignee is not None:
                raise serializers.ValidationError(
                    {'assigned_to': 'Upward requests go to the role queue to be claimed or assigned by leadership.'}
                )
        else:
            if expected_next:
                next_label = OrganizationRole(expected_next).label
                actor_label = OrganizationRole(actor_role).label
                msg = f'Requests can only target {next_label} (one rank up) or a specific {actor_label} peer.'
            else:
                msg = 'Admins can only send same-level peer requests to another Admin.'
            raise serializers.ValidationError({'target_role': msg})

        attrs['target_role'] = target_role
        attrs['_is_peer'] = is_peer
        return attrs

    def create(self, validated_data):
        is_peer = validated_data.pop('_is_peer', False)
        return SupportRequest.objects.create(
            organization=self.context['organization'],
            created_by=self.context['request'].user,
            is_peer=is_peer,
            **validated_data,
        )


class SupportRequestUpdateSerializer(serializers.ModelSerializer):
    """
    Validates updating SupportRequest status or assignee:
    - Higher rank (> target_role) can assign/reassign to a member of target_role, or update status.
    - Current assignee can update status or release (unassign) an upward request back to the queue.
    """

    assigned_to = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = SupportRequest
        fields = ('status', 'assigned_to')

    def validate(self, attrs):
        support_request = self.instance
        organization = self.context['organization']
        membership = self.context['membership']
        actor = self.context['request'].user

        is_assignee = support_request.assigned_to_id == actor.id
        is_higher_rank = ROLE_RANK[membership.role] > ROLE_RANK[support_request.target_role]

        if 'assigned_to' in attrs:
            new_assignee = attrs['assigned_to']
            if new_assignee is None:
                if support_request.is_peer:
                    raise serializers.ValidationError(
                        {'assigned_to': 'Peer requests must remain assigned to a specific teammate.'}
                    )
                if not (is_assignee or is_higher_rank):
                    raise serializers.ValidationError(
                        {'assigned_to': 'Only the current owner or a higher rank can release this request.'}
                    )
            else:
                if not is_higher_rank:
                    raise serializers.ValidationError(
                        {'assigned_to': 'Only a higher rank above this queue can assign requests.'}
                    )
                target_membership = OrganizationMember.objects.filter(
                    organization=organization,
                    user=new_assignee,
                ).first()
                if not target_membership or target_membership.role != support_request.target_role:
                    role_label = OrganizationRole(support_request.target_role).label
                    raise serializers.ValidationError(
                        {'assigned_to': f'Assignee must be a {role_label} member of this organization.'}
                    )

        if 'status' in attrs and not (is_assignee or is_higher_rank):
            raise serializers.ValidationError(
                'Only the assigned owner or a higher rank can update this request status.'
            )

        return attrs

    def update(self, instance, validated_data):
        for field, value in validated_data.items():
            setattr(instance, field, value)

        if 'assigned_to' in validated_data and 'status' not in validated_data:
            if instance.assigned_to_id is None and instance.status == SupportRequest.Status.IN_PROGRESS:
                instance.status = SupportRequest.Status.OPEN
            elif instance.assigned_to_id is not None and instance.status == SupportRequest.Status.OPEN:
                instance.status = SupportRequest.Status.IN_PROGRESS

        if 'status' in validated_data:
            if instance.status == SupportRequest.Status.RESOLVED:
                instance.resolved_at = instance.resolved_at or timezone.now()
            else:
                instance.resolved_at = None

        instance.save()
        return instance


class TicketSerializer(serializers.ModelSerializer):
    """
    Read serializer for Ticket listings and details.
    """

    organization_name = serializers.CharField(source='organization.name', read_only=True)
    organization_slug = serializers.CharField(source='organization.slug', read_only=True)
    priority_display = serializers.CharField(source='get_priority_display', read_only=True)
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    created_by_id = serializers.IntegerField(source='created_by.id', read_only=True)
    created_by_name = serializers.CharField(source='created_by.full_name', read_only=True)
    created_by_email = serializers.EmailField(source='created_by.email', read_only=True)
    assigned_to_id = serializers.IntegerField(
        source='assigned_to.id', read_only=True, allow_null=True
    )
    assigned_to_name = serializers.CharField(
        source='assigned_to.full_name', read_only=True, allow_null=True
    )
    assigned_to_email = serializers.EmailField(
        source='assigned_to.email', read_only=True, allow_null=True
    )
    comments_count = serializers.SerializerMethodField()

    class Meta:
        model = Ticket
        fields = (
            'id',
            'code',
            'organization',
            'organization_name',
            'organization_slug',
            'title',
            'description',
            'priority',
            'priority_display',
            'status',
            'status_display',
            'created_by_id',
            'created_by_name',
            'created_by_email',
            'assigned_to_id',
            'assigned_to_name',
            'assigned_to_email',
            'comments_count',
            'resolved_at',
            'created_at',
            'updated_at',
        )

    def get_comments_count(self, obj):
        return obj.comments.count()


class TicketCreateUpdateSerializer(serializers.ModelSerializer):
    """
    Write serializer for creating and updating Tickets (Staff, Manager, Admin only).
    Enforces downward/peer role-rank assignment rules.
    """

    assigned_to = serializers.PrimaryKeyRelatedField(
        queryset=User.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Ticket
        fields = ('title', 'description', 'priority', 'status', 'assigned_to')

    def validate_title(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('Ticket title cannot be blank.')
        return cleaned

    def validate(self, attrs):
        membership = self.context['membership']
        organization = self.context['organization']

        if not is_operator_role(membership.role):
            raise serializers.ValidationError(
                'Only Staff, Manager, or Admin members can create or modify tickets.'
            )

        if 'assigned_to' in attrs:
            validate_ticket_assignee(organization, membership.role, attrs['assigned_to'])

        return attrs

    def create(self, validated_data):
        status_value = validated_data.get('status', Ticket.Status.OPEN)
        resolved_at = timezone.now() if status_value == Ticket.Status.RESOLVED else None

        return Ticket.objects.create(
            organization=self.context['organization'],
            created_by=self.context['request'].user,
            resolved_at=resolved_at,
            **validated_data,
        )

    def update(self, instance, validated_data):
        for field, value in validated_data.items():
            setattr(instance, field, value)

        if 'status' in validated_data:
            if instance.status == Ticket.Status.RESOLVED:
                instance.resolved_at = instance.resolved_at or timezone.now()
            else:
                instance.resolved_at = None

        instance.save()
        return instance
