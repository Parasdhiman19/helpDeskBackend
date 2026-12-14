from django.contrib import admin

from .models import SupportRequest, Ticket, TicketComment


@admin.register(SupportRequest)
class SupportRequestAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'title',
        'organization',
        'category',
        'priority',
        'status',
        'target_role',
        'created_by',
        'assigned_to',
        'created_at',
    )
    list_filter = ('status', 'priority', 'category', 'target_role')
    search_fields = ('code', 'title', 'created_by__email', 'assigned_to__email')


@admin.register(Ticket)
class TicketAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'title',
        'organization',
        'priority',
        'status',
        'created_by',
        'assigned_to',
        'created_at',
    )
    list_filter = ('status', 'priority')
    search_fields = ('code', 'title', 'created_by__email', 'assigned_to__email')


@admin.register(TicketComment)
class TicketCommentAdmin(admin.ModelAdmin):
    list_display = ('id', 'author', 'ticket', 'request', 'created_at')
    search_fields = ('body', 'author__email')
