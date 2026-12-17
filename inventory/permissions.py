from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied

from .models import User


def role_required(*allowed_roles):
    """Restrict view access to authenticated active users holding one of allowed_roles."""

    def decorator(view_func):
        @login_required
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            user = request.user
            if not user.is_active:
                raise PermissionDenied('Account is deactivated.')
            if user.is_superuser or user.role in allowed_roles:
                return view_func(request, *args, **kwargs)
            raise PermissionDenied('You do not have permission to access this page.')

        return _wrapped

    return decorator


owner_required = role_required(User.Role.OWNER)
pharmacist_or_owner_required = role_required(User.Role.OWNER, User.Role.PHARMACIST)
any_staff_required = role_required(
    User.Role.OWNER,
    User.Role.PHARMACIST,
)
