from django.conf import settings
from django.db import models
from django.db.models import Q

from organizations.models import Organization, OrganizationRole


# Numeric hierarchy used to enforce downward tickets & upward requests
ROLE_RANK = {
    OrganizationRole.EMPLOYEE: 1,
    OrganizationRole.STAFF: 2,
    OrganizationRole.MANAGER: 3,
    OrganizationRole.ADMIN: 4,
}

# Strict single-step escalation path for upward requests
NEXT_ROLE = {
    OrganizationRole.EMPLOYEE: OrganizationRole.STAFF,
    OrganizationRole.STAFF: OrganizationRole.MANAGER,
    OrganizationRole.MANAGER: OrganizationRole.ADMIN,
}


def generate_org_code(model_cls, organization, prefix):
    """
    Generate the next sequential per-organization code (e.g. REQ-1, TKT-1).
    Parses the highest existing numeric suffix rather than count() so deletions never collide.
    """
    existing_codes = model_cls.objects.filter(organization=organization).values_list(
        'code', flat=True
    )
    max_num = 0
    for code in existing_codes:
        if code and '-' in code:
            suffix = code.rsplit('-', 1)[-1]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
    return f'{prefix}-{max_num + 1}'


class WorkPriority(models.TextChoices):
    LOW = 'LOW', 'Low'
    MEDIUM = 'MEDIUM', 'Medium'
    HIGH = 'HIGH', 'High'
    URGENT = 'URGENT', 'Urgent'


class SupportRequest(models.Model):
    """
    Bottom-up (strict 1 rank up to a role queue) or peer-to-peer (same role, specific person)
    request raised inside an Organization.
    """

    class Category(models.TextChoices):
        IT = 'IT', 'IT Support'
        ACCESS = 'ACCESS', 'Access & Permissions'
        HARDWARE = 'HARDWARE', 'Hardware'
        HR = 'HR', 'HR & Operations'
        GENERAL = 'GENERAL', 'General'

    class Status(models.TextChoices):
        OPEN = 'OPEN', 'Open'
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        RESOLVED = 'RESOLVED', 'Resolved'
        DECLINED = 'DECLINED', 'Declined'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='requests',
    )
    code = models.CharField(max_length=20, blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    category = models.CharField(
        max_length=20,
        choices=Category.choices,
        default=Category.GENERAL,
    )
    priority = models.CharField(
        max_length=20,
        choices=WorkPriority.choices,
        default=WorkPriority.MEDIUM,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )
    target_role = models.CharField(
        max_length=20,
        choices=OrganizationRole.choices,
        default=OrganizationRole.STAFF,
    )
    is_peer = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='created_requests',
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_requests',
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'code'],
                name='unique_request_code_per_org',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.code and self.organization_id:
            self.code = generate_org_code(SupportRequest, self.organization, 'REQ')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.code} ({self.organization.slug}): {self.title}'


class Ticket(models.Model):
    """
    Top-down operational work item created by Staff, Manager, or Admin
    and assigned at equal or lower rank.
    """

    class Status(models.TextChoices):
        OPEN = 'OPEN', 'Open'
        IN_PROGRESS = 'IN_PROGRESS', 'In Progress'
        RESOLVED = 'RESOLVED', 'Resolved'

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name='tickets',
    )
    code = models.CharField(max_length=20, blank=True)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True)
    priority = models.CharField(
        max_length=20,
        choices=WorkPriority.choices,
        default=WorkPriority.MEDIUM,
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.OPEN,
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='created_tickets',
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='assigned_tickets',
    )
    resolved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(
                fields=['organization', 'code'],
                name='unique_ticket_code_per_org',
            ),
        ]

    def save(self, *args, **kwargs):
        if not self.code and self.organization_id:
            self.code = generate_org_code(Ticket, self.organization, 'TKT')
        super().save(*args, **kwargs)

    def __str__(self):
        return f'{self.code} ({self.organization.slug}): {self.title}'


class TicketComment(models.Model):
    """
    Reply/activity comment attached to either a Ticket or a SupportRequest.
    """

    ticket = models.ForeignKey(
        Ticket,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='comments',
    )
    request = models.ForeignKey(
        SupportRequest,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='comments',
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='ticket_comments',
    )
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(ticket__isnull=False, request__isnull=True)
                    | Q(ticket__isnull=True, request__isnull=False)
                ),
                name='comment_exactly_one_target',
            ),
        ]

    def __str__(self):
        target = self.ticket.code if self.ticket_id else self.request.code
        return f'Comment by {self.author.email} on {target}'
