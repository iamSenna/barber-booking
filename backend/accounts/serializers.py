from rest_framework import serializers

from core.serializers import DetailSerializer

from .models import User

__all__ = ["DetailSerializer", "LoginSerializer", "UserSerializer"]


class LoginSerializer(serializers.Serializer[None]):
    phone = serializers.CharField(max_length=16, trim_whitespace=True)
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)


class UserSerializer(serializers.ModelSerializer[User]):
    class Meta:
        model = User
        fields = ["id", "phone", "name", "role"]
        read_only_fields = fields
