from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated, AllowAny


class PingViewSet(viewsets.GenericViewSet):
    permission_classes = [AllowAny]

    @action(detail=False, methods=['get'], permission_classes=[AllowAny])
    def ping(self, request):
        """
        Проверка доступности сервиса (без авторизации)
        """
        # Успех = статус 200 OK
        return Response({'message': 'pong'})

    @action(detail=False, methods=['get'], permission_classes=[IsAuthenticated])
    def echo(self, request):
        """
        Проверка авторизации. Принимает необязательный параметр 'message'.
        """
        message = request.query_params.get('message', 'Service is working!')
        return Response({
            'message': message,
            'user': request.user.username,
            'user_id': request.user.id,
        })