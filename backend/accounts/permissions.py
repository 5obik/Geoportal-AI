from rest_framework.permissions import BasePermission


class IsOwner(BasePermission):
    """Uprawnienie ograniczające dostęp wyłącznie do właściciela obiektu.

    Permission allowing access only to the owner of an object.
    """

    def has_object_permission(self, request, view, obj) -> bool:
        """Sprawdza, czy obiekt należy do aktualnie zalogowanego użytkownika.

        Return True when the object belongs to the authenticated user.
        """
        return getattr(obj, "owner_id", None) == request.user.id
