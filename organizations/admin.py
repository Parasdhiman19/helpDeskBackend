from django.contrib import admin
from .models import Invitation, Organization, OrganizationMember


@admin.register(Organization)
class OrganizationAdmin(admin.ModelAdmin):
    list_display = ('name', 'slug', 'support_email', 'created_by', 'created_at')
    search_fields = ('name', 'slug', 'support_email')
    prepopulated_fields = {'slug': ('name',)}
    readonly_fields = ('created_at', 'updated_at')


@admin.register(OrganizationMember)
class OrganizationMemberAdmin(admin.ModelAdmin):
    list_display = ('user', 'organization', 'role', 'joined_at')
    list_filter = ('role', 'organization')
    search_fields = ('user__email', 'user__full_name', 'organization__name')
    readonly_fields = ('joined_at',)


@admin.register(Invitation)
class InvitationAdmin(admin.ModelAdmin):
    list_display = ('email', 'organization', 'role', 'status', 'expires_at', 'created_at')
    list_filter = ('status', 'role', 'organization')
    search_fields = ('email', 'organization__name')
    readonly_fields = ('token', 'created_at')
