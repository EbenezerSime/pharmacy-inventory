from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

from .models import User


class EmailOrPhoneBackend(ModelBackend):
    """Authenticate an active user by either email address (case-insensitive) or phone number."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        identifier = (username or kwargs.get('email') or kwargs.get('phone') or '').strip()
        if not identifier or not password:
            return None

        user = User.objects.filter(
            Q(email__iexact=identifier) | Q(phone=identifier)
        ).first()
        if user and user.check_password(password) and self.user_can_authenticate(user):
            return user
        return None
