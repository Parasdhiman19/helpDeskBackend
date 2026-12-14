import logging

from django.conf import settings
from django.db import transaction
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken

from config.email import send_otp_email

from .models import User
from .serializers import (
    LoginSerializer,
    RegisterSerializer,
    ResendOtpSerializer,
    VerifyOtpSerializer,
)
from .utils import generate_otp, get_tokens_for_user, set_otp_cache

logger = logging.getLogger(__name__)


def _set_refresh_cookie(response, refresh_token: str) -> None:
    response.set_cookie(
        key='refresh_token',
        value=refresh_token,
        httponly=True,
        samesite=settings.REFRESH_COOKIE_SAMESITE,
        secure=settings.REFRESH_COOKIE_SECURE,
        path='/',
    )


def _clear_refresh_cookie(response) -> None:
    response.delete_cookie(
        key='refresh_token',
        path='/',
        samesite=settings.REFRESH_COOKIE_SAMESITE,
    )


def _dispatch_otp(user) -> tuple[bool, str | None]:
    """Generate, cache, and email a 6-digit OTP; returns (success, error_detail)."""
    otp = generate_otp()
    set_otp_cache(user.email, otp)
    if settings.DEBUG:
        print(f"\n🔑 [DEBUG] OTP for {user.email}: {otp}\n")
    try:
        send_otp_email(user.email, otp, full_name=user.full_name)
        return True, None
    except Exception as exc:
        logger.exception('Failed to send OTP email to %s: %s', user.email, exc)
        detail = f'Email delivery failed: {exc}' if settings.DEBUG else 'Could not send verification email. Please try again later.'
        return False, detail


class RegisterView(APIView):
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        if serializer.is_valid():
            with transaction.atomic():
                user = serializer.save()
                sent, err_detail = _dispatch_otp(user)
                if not sent:
                    transaction.set_rollback(True)
                    return Response(
                        {'detail': err_detail},
                        status=status.HTTP_502_BAD_GATEWAY,
                    )
            return Response({'message': 'Otp Sent successfully'}, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class VerifyOtpView(APIView):
    def post(self , request):
        serializer = VerifyOtpSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.validated_data['user']
            user.is_verified = True
            user.save()
            tokens = get_tokens_for_user(user)
            response = Response({
                'message' : 'Account verified successlfully',
                'access': tokens['access'],
                'user':{
                    'id': user.id ,
                    'email': user.email,
                    'full_name' : user.full_name,
                }
            } , status=status.HTTP_200_OK)
            _set_refresh_cookie(response, tokens['refresh'])
            return response
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    

class ResendOtpView(APIView):
    def post(self, request):
        serializer = ResendOtpSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.validated_data['user']
            sent, err_detail = _dispatch_otp(user)
            if not sent:
                return Response(
                    {'detail': err_detail},
                    status=status.HTTP_502_BAD_GATEWAY,
                )
            return Response({'message': 'Otp Resend successfully'}, status=status.HTTP_200_OK)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class CustomTokenRefreshView(APIView):
    def post(self, request):
        refresh_token = request.COOKIES.get('refresh_token') or request.data.get('refresh')
        if not refresh_token:
            return Response({'detail': 'Refresh token not found.'}, status=status.HTTP_401_UNAUTHORIZED)
        
        serializer = TokenRefreshSerializer(data={'refresh': refresh_token})
        try:
            if serializer.is_valid():
                access = serializer.validated_data.get('access')
                new_refresh = serializer.validated_data.get('refresh')
                
                response = Response({'access': access}, status=status.HTTP_200_OK)
                if new_refresh:
                    _set_refresh_cookie(response, new_refresh)
                return response
            return Response(serializer.errors, status=status.HTTP_401_UNAUTHORIZED)
        except TokenError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_401_UNAUTHORIZED)
         


class LoginView(APIView):
    def post(self , request):
        serializer = LoginSerializer(data=request.data)
        if serializer.is_valid():
            user = serializer.validated_data['user']
            tokens = get_tokens_for_user(user)
            response = Response({
                'message' : 'Logged in successlfully',
                'access': tokens['access'],
                'user':{
                    'id': user.id ,
                    'email': user.email,
                    'full_name' : user.full_name,
                }
            } , status=status.HTTP_200_OK)
            _set_refresh_cookie(response, tokens['refresh'])
            return response
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class LogoutView(APIView):
    def post(self, request):
        refresh_token = request.COOKIES.get('refresh_token') or request.data.get('refresh')
        if refresh_token:
            try:
                token = RefreshToken(refresh_token)
                token.blacklist()
            except TokenError:
                # Token already expired or blacklisted; still clear the cookie cleanly
                pass

        response = Response({'message': 'Logged out successfully.'}, status=status.HTTP_200_OK)
        _clear_refresh_cookie(response)
        return response
        