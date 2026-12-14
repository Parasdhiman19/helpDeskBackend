from django.urls import path
from .views import RegisterView, VerifyOtpView, ResendOtpView, CustomTokenRefreshView, LoginView, LogoutView

urlpatterns = [
    path('register/', RegisterView.as_view(), name='register'),
    path('login/', LoginView.as_view(), name='login'),
    path('logout/', LogoutView.as_view(), name='logout'),
    path('verify-otp/', VerifyOtpView.as_view(), name='verify-otp'),
    path('resend-otp/', ResendOtpView.as_view(), name='resend-otp'),
    path('token/refresh/', CustomTokenRefreshView.as_view(), name='token-refresh'),
]
