from rest_framework import serializers


class DetailSerializer(serializers.Serializer[None]):
    """Corpo padrão das respostas só com mensagem (`{"detail": "..."}`).

    `code` entra quando a SPA precisa distinguir casos com o mesmo status (por exemplo, o
    404 de host da plataforma do 404 de barbearia inexistente).
    """

    detail = serializers.CharField()
    code = serializers.CharField(required=False)
