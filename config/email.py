import html
import json
import logging
import ssl
import urllib.error
import urllib.request
from email.utils import parseaddr

import certifi
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMultiAlternatives
from django.core.mail.backends.base import BaseEmailBackend

logger = logging.getLogger(__name__)

BREVO_SMTP_EMAIL_URL = 'https://api.brevo.com/v3/smtp/email'


def _format_recipient(address):
    name, email_addr = parseaddr(address or '')
    entry = {'email': email_addr or address}
    if name:
        entry['name'] = name
    return entry


class BrevoEmailBackend(BaseEmailBackend):
    """Django EmailBackend that delivers transactional emails via Brevo HTTP API v3."""

    def __init__(self, fail_silently=False, **kwargs):
        super().__init__(fail_silently=fail_silently, **kwargs)
        self.api_key = getattr(settings, 'BREVO_API_KEY', '') or ''
        self.timeout = kwargs.get('timeout', 10)

    def send_messages(self, email_messages):
        if not email_messages:
            return 0

        if not self.api_key:
            msg = 'BREVO_API_KEY is not configured.'
            if self.fail_silently:
                logger.warning(msg)
                return 0
            raise ImproperlyConfigured(msg)

        sent_count = 0
        for message in email_messages:
            if self._send_single(message):
                sent_count += 1
        return sent_count

    def _build_payload(self, message):
        raw_from = message.from_email or settings.DEFAULT_FROM_EMAIL
        sender_name, sender_email = parseaddr(raw_from)
        sender = {'email': sender_email or raw_from}
        resolved_name = sender_name or getattr(settings, 'BREVO_SENDER_NAME', '')
        if resolved_name:
            sender['name'] = resolved_name

        payload = {
            'sender': sender,
            'to': [_format_recipient(addr) for addr in message.to],
            'subject': message.subject or '',
            'textContent': message.body or '',
        }

        if message.cc:
            payload['cc'] = [_format_recipient(addr) for addr in message.cc]
        if message.bcc:
            payload['bcc'] = [_format_recipient(addr) for addr in message.bcc]
        if message.reply_to:
            payload['replyTo'] = _format_recipient(message.reply_to[0])

        for content, mimetype in getattr(message, 'alternatives', []):
            if mimetype == 'text/html' and content:
                payload['htmlContent'] = content
                break

        return payload

    def _send_single(self, message):
        if not message.to:
            return False

        payload = self._build_payload(message)
        request = urllib.request.Request(
            BREVO_SMTP_EMAIL_URL,
            data=json.dumps(payload).encode('utf-8'),
            headers={
                'accept': 'application/json',
                'content-type': 'application/json',
                'api-key': self.api_key,
            },
            method='POST',
        )

        ssl_context = ssl.create_default_context(cafile=certifi.where())
        try:
            with urllib.request.urlopen(request, timeout=self.timeout, context=ssl_context) as response:
                if 200 <= response.status < 300:
                    return True
                raise RuntimeError(f'Brevo API returned unexpected status {response.status}')
        except urllib.error.HTTPError as exc:
            error_body = exc.read().decode('utf-8', errors='replace')
            logger.error('Brevo API HTTP %s error: %s', exc.code, error_body)
            if not self.fail_silently:
                raise RuntimeError(f'Brevo API error ({exc.code}): {error_body}') from exc
            return False
        except Exception as exc:
            logger.error('Brevo email delivery failed: %s', exc)
            if not self.fail_silently:
                raise
            return False


def send_otp_email(recipient_email: str, otp_code: str, full_name: str = '') -> None:
    """Send a 6-digit verification OTP email using Django's active EMAIL_BACKEND."""
    greeting_name = html.escape(full_name.strip() or 'there')
    safe_otp = html.escape(otp_code)

    subject = 'Your HelpDesk verification code'
    text_body = (
        f'Hi {full_name.strip() or "there"},\n\n'
        f'Your HelpDesk verification code is: {otp_code}\n\n'
        'This code expires in 5 minutes. If you did not request this, you can safely ignore this email.\n'
    )
    html_body = (
        '<div style="font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', sans-serif; '
        'max-width: 480px; margin: 0 auto; padding: 24px; color: #1f1b16; background: #fbf9f5; '
        'border: 1px solid #e6dfd3; border-radius: 12px;">'
        '<h2 style="margin: 0 0 12px; font-size: 20px;">Verify your HelpDesk account</h2>'
        f'<p style="margin: 0 0 16px; line-height: 1.5;">Hi {greeting_name},</p>'
        '<p style="margin: 0 0 16px; line-height: 1.5;">Use the verification code below to finish signing up:</p>'
        f'<div style="font-size: 28px; font-weight: 700; letter-spacing: 6px; text-align: center; '
        'padding: 14px 20px; margin: 16px 0; background: #ffffff; border: 1px solid #e6dfd3; '
        f'border-radius: 8px;">{safe_otp}</div>'
        '<p style="margin: 16px 0 0; font-size: 13px; color: #6e6559;">'
        'This code expires in 5 minutes. If you did not request it, please ignore this email.'
        '</p></div>'
    )

    msg = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[recipient_email],
    )
    msg.attach_alternative(html_body, 'text/html')
    msg.send(fail_silently=False)


def send_invitation_email(invite) -> None:
    """Send an organization invitation email using Django's active EMAIL_BACKEND."""
    org_name = invite.organization.name
    role_label = invite.get_role_display()
    inviter_name = (
        invite.invited_by.full_name.strip() or invite.invited_by.email
        if invite.invited_by
        else 'An administrator'
    )

    safe_org = html.escape(org_name)
    safe_role = html.escape(role_label)
    safe_inviter = html.escape(inviter_name)

    subject = f"You're invited to join {org_name} on HelpDesk"
    text_body = (
        f'Hi,\n\n'
        f'{inviter_name} invited you to join {org_name} on HelpDesk as {role_label}.\n\n'
        'Sign in to HelpDesk with this email address and open your Notifications / Invitations panel to accept.\n'
    )
    html_body = (
        '<div style="font-family: -apple-system, BlinkMacSystemFont, \'Segoe UI\', sans-serif; '
        'max-width: 520px; margin: 0 auto; padding: 24px; color: #1f1b16; background: #fbf9f5; '
        'border: 1px solid #e6dfd3; border-radius: 12px;">'
        f'<h2 style="margin: 0 0 12px; font-size: 20px;">Invitation to {safe_org}</h2>'
        f'<p style="margin: 0 0 16px; line-height: 1.5;">'
        f'<strong>{safe_inviter}</strong> invited you to join <strong>{safe_org}</strong> as <strong>{safe_role}</strong>.'
        '</p>'
        '<p style="margin: 0; font-size: 14px; color: #6e6559; line-height: 1.5;">'
        'Sign in to HelpDesk with this email address and accept the invitation from your dashboard.'
        '</p></div>'
    )

    msg = EmailMultiAlternatives(
        subject=subject,
        body=text_body,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[invite.email],
    )
    msg.attach_alternative(html_body, 'text/html')
    msg.send(fail_silently=False)
