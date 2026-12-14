import json
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

from django.core import mail
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from config.email import BREVO_SMTP_EMAIL_URL, BrevoEmailBackend, send_invitation_email, send_otp_email


class _DummyHttpResponse:
    def __init__(self, status_code=201, body=b'{"messageId":"<msg@brevo>"}'):
        self.status = status_code
        self._body = BytesIO(body)

    def read(self):
        return self._body.read()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class BrevoEmailTests(TestCase):
    @override_settings(BREVO_API_KEY='xkeysib-test-key', BREVO_SENDER_NAME='HelpDesk', DEFAULT_FROM_EMAIL='noreply@example.com')
    @patch('config.email.urllib.request.urlopen')
    def test_brevo_backend_builds_expected_payload(self, mock_urlopen):
        mock_urlopen.return_value = _DummyHttpResponse(status_code=201)

        msg = EmailMultiAlternatives(
            subject='Test Subject',
            body='Plain text body',
            from_email='noreply@example.com',
            to=['user@example.com'],
        )
        msg.attach_alternative('<p>HTML body</p>', 'text/html')

        backend = BrevoEmailBackend()
        sent = backend.send_messages([msg])

        self.assertEqual(sent, 1)
        mock_urlopen.assert_called_once()
        req = mock_urlopen.call_args.args[0]
        self.assertEqual(req.full_url, BREVO_SMTP_EMAIL_URL)
        self.assertEqual(req.get_header('Api-key'), 'xkeysib-test-key')
        payload = json.loads(req.data.decode('utf-8'))
        self.assertEqual(payload['sender'], {'email': 'noreply@example.com', 'name': 'HelpDesk'})
        self.assertEqual(payload['to'], [{'email': 'user@example.com'}])
        self.assertEqual(payload['subject'], 'Test Subject')
        self.assertEqual(payload['textContent'], 'Plain text body')
        self.assertEqual(payload['htmlContent'], '<p>HTML body</p>')

    @override_settings(BREVO_API_KEY='')
    def test_brevo_backend_requires_api_key(self):
        backend = BrevoEmailBackend(fail_silently=False)
        msg = EmailMultiAlternatives(subject='Hi', body='Body', to=['user@example.com'])
        with self.assertRaises(ImproperlyConfigured):
            backend.send_messages([msg])

    @override_settings(
        CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
        DEFAULT_FROM_EMAIL='noreply@example.com',
    )
    def test_register_sends_otp_email(self):
        client = APIClient()
        response = client.post(
            '/api/auth/register/',
            {
                'full_name': 'Alice Doe',
                'email': 'alice@example.com',
                'password': 'StrongPassword123!',
            },
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['alice@example.com'])
        self.assertIn('verification code', mail.outbox[0].subject.lower())

    @override_settings(DEFAULT_FROM_EMAIL='noreply@example.com')
    def test_send_invitation_email_renders_details(self):
        fake_invite = SimpleNamespace(
            email='invitee@example.com',
            organization=SimpleNamespace(name='Acme <Ops>'),
            invited_by=SimpleNamespace(full_name='Jane Admin', email='jane@example.com'),
            get_role_display=lambda: 'Staff',
        )
        send_invitation_email(fake_invite)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['invitee@example.com'])
        self.assertIn('Acme <Ops>', mail.outbox[0].subject)
        self.assertIn('Acme &lt;Ops&gt;', mail.outbox[0].alternatives[0][0])

    @override_settings(DEFAULT_FROM_EMAIL='noreply@example.com')
    def test_send_otp_email_escapes_html(self):
        send_otp_email('bob@example.com', '123456', full_name='<Bob>')
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('123456', mail.outbox[0].body)
        self.assertIn('&lt;Bob&gt;', mail.outbox[0].alternatives[0][0])


class ProductionDeployConfigTests(TestCase):
    def test_health_endpoint_returns_ok(self):
        client = APIClient()
        response = client.get('/api/health/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.json(), {'status': 'ok'})

    @override_settings(REFRESH_COOKIE_SECURE=True, REFRESH_COOKIE_SAMESITE='None')
    def test_refresh_cookie_helper_applies_cross_site_flags(self):
        from django.http import HttpResponse
        from accounts.views import _set_refresh_cookie

        resp = HttpResponse()
        _set_refresh_cookie(resp, 'dummy-refresh')
        cookie = resp.cookies['refresh_token']
        self.assertTrue(cookie['secure'])
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'None')
