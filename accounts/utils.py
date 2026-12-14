import secrets
from django.core.cache import cache
from rest_framework.exceptions import ValidationError
from rest_framework_simplejwt.tokens import RefreshToken

def generate_otp() -> str:
    """
    Generate a cryptographically secure 6-digit numerical OTP.
    """
    return str(secrets.randbelow(900000) + 100000)


def set_otp_cache(email: str, otp_code: str, timeout: int = 300) -> None:
    """
    Store an OTP code in Redis tied to the user's email with a 5-minute TTL.
    """
    key = f"otp:{email.lower()}"
    key_attempts = f"otp_attempts:{email.lower()}"
    cache.set(key, otp_code, timeout=timeout)
    cache.set(key_attempts, 0, timeout=timeout)


def verify_otp_cache(email: str, entered_otp: str) -> bool:
    """
    Verify the entered OTP against Redis.
    If valid, burn (delete) the OTP immediately to prevent reuse.
    """
    key_otp = f"otp:{email.lower()}"
    key_attempts = f"otp_attempts:{email.lower()}"
    cached_otp = cache.get(key_otp)

    if cached_otp is None:
        return False

    if cached_otp == entered_otp:
        cache.delete(key_otp)
        cache.delete(key_attempts)
        return True
    else:
        attempts =  cache.incr(key_attempts)
        if attempts >= 3:
            cache.delete(key_otp)
            cache.delete(key_attempts)
            raise ValidationError("Too many attempts , Please try again later")
    return False

def get_tokens_for_user(user):
    refresh = RefreshToken.for_user(user)
    return {
        "refresh": str(refresh),
        "access": str(refresh.access_token),
    }