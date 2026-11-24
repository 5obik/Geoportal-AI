from django.contrib.auth import get_user_model
from rest_framework import serializers

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    """Publiczny serializator danych uwierzytelnionego użytkownika.

    Public serializer representing the authenticated user.
    """

    class Meta:
        model = User
        fields = ("id", "username", "email")
        read_only_fields = ("id",)
