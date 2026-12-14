import email
from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from .utils import verify_otp_cache
User = get_user_model()


class RegisterSerializer(serializers.ModelSerializer):
    """
    Serializer for User registration.
    - Validates email uniqueness and format automatically via ModelSerializer.
    - Enforces secure password requirements.
    - Hashes password using CustomUserManager.create_user.
    - Ensures password is write-only so it is never exposed in responses.
    """
    password = serializers.CharField(
        write_only=True,
        required=True,
        min_length=8,
        style={'input_type': 'password'}
    )

    class Meta:
        model = User
        fields = ('id', 'full_name', 'email', 'password')
        extra_kwargs = {
            'email': {'required': True , 'validators': [], },
            'full_name': {'required': True},
        }
    
    def validate_email(self , value):
        email = value.lower().strip()
        existing_user = User.objects.filter(email__iexact=email).first()
        if existing_user and existing_user.is_verified :
            raise serializers.ValidationError("User with this email already exists")
        return email


    def validate_password(self, value):
        """
        Run password through Django's configured password validators
        (similarity, min length, common passwords, entirely numeric).
        """
        try:
            validate_password(value)
        except DjangoValidationError as exc:
            raise serializers.ValidationError(list(exc.messages))
        return value

    def create(self, validated_data):
        email = validated_data['email']
        existing_user = User.objects.filter(email__iexact=email).first()
        # If user exists but was never verified, update their info!
        if existing_user and not existing_user.is_verified:
            existing_user.full_name = validated_data['full_name']
            existing_user.set_password(validated_data['password'])
            existing_user.save()
            return existing_user
        # Otherwise, create a brand new user
        return User.objects.create_user(
            email=email,
            full_name=validated_data['full_name'],
            password=validated_data['password']
        )



class VerifyOtpSerializer(serializers.Serializer):
    email = serializers.EmailField()
    otp = serializers.CharField()

    def validate(self , attrs):
        email = attrs.get('email').lower().strip()
        otp = attrs.get('otp')
        user = User.objects.filter(email__iexact=email).first()

        if not otp :
            raise serializers.ValidationError("OTP is required")
        
        if not user:
            raise serializers.ValidationError("User not found")

        if not verify_otp_cache(email , otp):
            raise serializers.ValidationError("Invalid OTP")
        
        attrs['user'] = user
        return attrs

        
        
class ResendOtpSerializer(serializers.Serializer):
    email = serializers.EmailField()

    def validate(self , attrs):
        email = attrs.get('email').lower().strip()
        user = User.objects.filter(email__iexact=email).first()

        if not user:
            raise serializers.ValidationError("User not found")
        
        if user.is_verified:
            raise serializers.ValidationError("User is already verified")
        attrs['user'] = user 
        return attrs    


class LoginSerializer(serializers.Serializer):
    email = serializers.EmailField()
    password = serializers.CharField(
        write_only=True,
        required=True,
        min_length=8,
        style={'input_type': 'password'}
    )

    def validate(self , attrs):
        email = attrs.get('email').lower().strip()
        password = attrs.get('password')
        user = User.objects.filter(email__iexact=email).first()

        if not user:
            raise serializers.ValidationError("User not found")
        
        if not user.check_password(password):
            raise serializers.ValidationError("Invalid password")
        
        if not user.is_verified:
            raise serializers.ValidationError("User is not verified")
        
        attrs['user'] = user
        return attrs    
    