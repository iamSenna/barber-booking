from rest_framework import serializers

from .models import User


class LoginSerializer(serializers.Serializer[None]):
    phone = serializers.CharField(max_length=16, trim_whitespace=True)
    password = serializers.CharField(max_length=128, trim_whitespace=False, write_only=True)


class UserSerializer(serializers.ModelSerializer[User]):
    class Meta:
        model = User
        fields = ["id", "phone", "name", "role"]
        read_only_fields = fields


class DetailSerializer(serializers.Serializer[None]):
    detail = serializers.CharField()
