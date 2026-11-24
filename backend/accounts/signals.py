from django.contrib.auth import get_user_model
from django.contrib.sessions.models import Session
from django.db.models.signals import post_delete
from django.dispatch import receiver
from django.utils import timezone


@receiver(post_delete, sender=get_user_model())
def purge_deleted_user_sessions(sender, instance, **kwargs) -> None:
    """Usuwa aktywne rekordy sesji Django należące do usuniętego użytkownika.

    Remove active Django session rows belonging to a deleted user.
    """
    target_uid = str(instance.pk)
    for session in Session.objects.filter(expire_date__gte=timezone.now()):
        if session.get_decoded().get("_auth_user_id") == target_uid:
            session.delete()
