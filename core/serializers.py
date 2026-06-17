from rest_framework import serializers


class EchoRequestSerializer(serializers.Serializer):
    """
    Сериализатор для эндпоинта echo
    """
    message = serializers.CharField(max_length=255, required=False)