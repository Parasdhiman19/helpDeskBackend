from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from organizations.models import Organization, OrganizationMember, OrganizationRole

from .models import SupportRequest, Ticket

User = get_user_model()


class RequestAndTicketWorkflowTests(TestCase):
    def setUp(self):
        self.client = APIClient()
        self.admin = User.objects.create_user(
            email='admin@example.com', password='Password123!', full_name='Admin User'
        )
        self.manager = User.objects.create_user(
            email='manager@example.com', password='Password123!', full_name='Manager User'
        )
        self.staff1 = User.objects.create_user(
            email='staff1@example.com', password='Password123!', full_name='Staff One'
        )
        self.staff2 = User.objects.create_user(
            email='staff2@example.com', password='Password123!', full_name='Staff Two'
        )
        self.emp1 = User.objects.create_user(
            email='emp1@example.com', password='Password123!', full_name='Emp One'
        )
        self.emp2 = User.objects.create_user(
            email='emp2@example.com', password='Password123!', full_name='Emp Two'
        )

        self.org = Organization.objects.create(name='Acme Corp', created_by=self.admin)
        for user, role in (
            (self.admin, OrganizationRole.ADMIN),
            (self.manager, OrganizationRole.MANAGER),
            (self.staff1, OrganizationRole.STAFF),
            (self.staff2, OrganizationRole.STAFF),
            (self.emp1, OrganizationRole.EMPLOYEE),
            (self.emp2, OrganizationRole.EMPLOYEE),
        ):
            OrganizationMember.objects.create(organization=self.org, user=user, role=role)

    def test_strict_upward_request_atomic_claim_and_member_scores(self):
        slug = self.org.slug

        # 1. Employee cannot skip ranks directly to Manager or Admin
        self.client.force_authenticate(user=self.emp1)
        bad_skip = self.client.post(
            f'/api/organizations/{slug}/requests/',
            {'title': 'Skip to Admin', 'target_role': 'ADMIN'},
            format='json',
        )
        self.assertEqual(bad_skip.status_code, status.HTTP_400_BAD_REQUEST)

        # 2. Employee cannot create operational Tickets
        bad_tkt = self.client.post(
            f'/api/organizations/{slug}/tickets/',
            {'title': 'Unauthorized Ticket'},
            format='json',
        )
        self.assertEqual(bad_tkt.status_code, status.HTTP_403_FORBIDDEN)

        # 3. Employee sends upward request -> defaults to Staff unclaimed queue
        req_res = self.client.post(
            f'/api/organizations/{slug}/requests/',
            {'title': 'VPN keeps disconnecting', 'category': 'IT', 'priority': 'HIGH'},
            format='json',
        )
        self.assertEqual(req_res.status_code, status.HTTP_201_CREATED)
        req_id = req_res.data['id']
        self.assertEqual(req_res.data['target_role'], 'STAFF')
        self.assertFalse(req_res.data['is_peer'])
        self.assertIsNone(req_res.data['assigned_to_id'])

        # 4. Staff One claims atomically; Staff Two trying to claim gets 409 Conflict
        self.client.force_authenticate(user=self.staff1)
        claim1 = self.client.post(f'/api/organizations/{slug}/requests/{req_id}/claim/')
        self.assertEqual(claim1.status_code, status.HTTP_200_OK)
        self.assertEqual(claim1.data['assigned_to_id'], self.staff1.id)
        self.assertEqual(claim1.data['status'], 'IN_PROGRESS')

        self.client.force_authenticate(user=self.staff2)
        claim2 = self.client.post(f'/api/organizations/{slug}/requests/{req_id}/claim/')
        self.assertEqual(claim2.status_code, status.HTTP_409_CONFLICT)

        # 5. Manager (higher rank) can reassign the Staff request to Staff Two and Staff Two resolves it
        self.client.force_authenticate(user=self.manager)
        reassign = self.client.patch(
            f'/api/organizations/{slug}/requests/{req_id}/',
            {'assigned_to': self.staff2.id},
            format='json',
        )
        self.assertEqual(reassign.status_code, status.HTTP_200_OK)
        self.assertEqual(reassign.data['assigned_to_id'], self.staff2.id)

        self.client.force_authenticate(user=self.staff2)
        resolve_req = self.client.patch(
            f'/api/organizations/{slug}/requests/{req_id}/',
            {'status': 'RESOLVED'},
            format='json',
        )
        self.assertEqual(resolve_req.status_code, status.HTTP_200_OK)
        self.assertIsNotNone(resolve_req.data['resolved_at'])

        # 6. Manager creates a Ticket -> cannot assign upward to Admin, can assign to Staff One & resolve
        self.client.force_authenticate(user=self.manager)
        upward_tkt = self.client.post(
            f'/api/organizations/{slug}/tickets/',
            {'title': 'Assign up', 'assigned_to': self.admin.id},
            format='json',
        )
        self.assertEqual(upward_tkt.status_code, status.HTTP_400_BAD_REQUEST)

        valid_tkt = self.client.post(
            f'/api/organizations/{slug}/tickets/',
            {'title': 'Rotate office Wi-Fi key', 'assigned_to': self.staff1.id},
            format='json',
        )
        self.assertEqual(valid_tkt.status_code, status.HTTP_201_CREATED)
        tkt_id = valid_tkt.data['id']

        self.client.force_authenticate(user=self.staff1)
        self.client.patch(
            f'/api/organizations/{slug}/tickets/{tkt_id}/',
            {'status': 'RESOLVED'},
            format='json',
        )

        # 7. Member scores endpoint reflects raised requests, handled requests, and handled tickets
        self.client.force_authenticate(user=self.emp1)
        members = self.client.get(f'/api/organizations/{slug}/members/').data
        by_email = {m['email']: m for m in members}
        self.assertEqual(by_email['emp1@example.com']['requests_created_count'], 1)
        self.assertEqual(by_email['staff2@example.com']['requests_handled_count'], 1)
        self.assertEqual(by_email['staff1@example.com']['tickets_handled_count'], 1)

    def test_peer_request_privacy_and_validation(self):
        slug = self.org.slug
        self.client.force_authenticate(user=self.emp1)

        # Same-level request without specific person fails
        no_person = self.client.post(
            f'/api/organizations/{slug}/requests/',
            {'title': 'Need peer help', 'target_role': 'EMPLOYEE'},
            format='json',
        )
        self.assertEqual(no_person.status_code, status.HTTP_400_BAD_REQUEST)

        # Same-level request to Staff fails (different role)
        wrong_role = self.client.post(
            f'/api/organizations/{slug}/requests/',
            {'title': 'Wrong role', 'target_role': 'EMPLOYEE', 'assigned_to': self.staff1.id},
            format='json',
        )
        self.assertEqual(wrong_role.status_code, status.HTTP_400_BAD_REQUEST)

        # Valid Employee -> Employee peer request succeeds
        peer_res = self.client.post(
            f'/api/organizations/{slug}/requests/',
            {
                'title': 'Share Q4 onboarding notes',
                'target_role': 'EMPLOYEE',
                'assigned_to': self.emp2.id,
            },
            format='json',
        )
        self.assertEqual(peer_res.status_code, status.HTTP_201_CREATED)
        peer_id = peer_res.data['id']
        self.assertTrue(peer_res.data['is_peer'])

        # Emp Two sees it in global /api/tickets/requests/ and can resolve it
        self.client.force_authenticate(user=self.emp2)
        global_reqs = self.client.get('/api/tickets/requests/').data
        self.assertEqual(len(global_reqs), 1)
        self.assertEqual(global_reqs[0]['id'], peer_id)

        resolved = self.client.patch(
            f'/api/organizations/{slug}/requests/{peer_id}/',
            {'status': 'RESOLVED'},
            format='json',
        )
        self.assertEqual(resolved.status_code, status.HTTP_200_OK)

        # Unrelated Staff member cannot peek at Employee-to-Employee peer request (403)
        self.client.force_authenticate(user=self.staff1)
        self.assertEqual(
            self.client.get(f'/api/organizations/{slug}/requests/{peer_id}/').status_code,
            status.HTTP_403_FORBIDDEN,
        )
