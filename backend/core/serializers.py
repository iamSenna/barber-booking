from rest_framework import serializers


class DetailSerializer(serializers.Serializer[None]):
    """Corpo padrão das respostas só com mensagem (`{"detail": "..."}`)."""

    detail = serializers.CharField()
