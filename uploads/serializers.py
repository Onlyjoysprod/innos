# images/serializers.py

from rest_framework import serializers
from .models import Image


class ImageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Image
        fields = '__all__'
        read_only_fields = ['created_at', 'updated_at']

    def validate(self, data):
        """
        Валидация на уровне сериализатора
        """
        MAX_IMAGES = 10

        # Определяем родительский объект
        hotel = data.get('hotel')
        room = data.get('room')
        apartment = data.get('apartment')

        if hotel:
            count = hotel.images.count()
            if self.instance:
                count -= 1
            if count >= MAX_IMAGES:
                raise serializers.ValidationError(
                    f'У отеля не может быть больше {MAX_IMAGES} изображений'
                )
        elif room:
            count = room.images.count()
            if self.instance:
                count -= 1
            if count >= MAX_IMAGES:
                raise serializers.ValidationError(
                    f'У номера не может быть больше {MAX_IMAGES} изображений'
                )
        elif apartment:
            count = apartment.images.count()
            if self.instance:
                count -= 1
            if count >= MAX_IMAGES:
                raise serializers.ValidationError(
                    f'У апартаментов не может быть больше {MAX_IMAGES} изображений'
                )

        return data