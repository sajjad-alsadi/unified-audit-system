from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied


def require_permission(code):
    def decorator(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if not request.user.has_permission(code):
                raise PermissionDenied
            return view(request, *args, **kwargs)

        wrapped.required_permission = code  # تنقله المحدِّدات الخارجية معها (functools.wraps)
        return wrapped

    return decorator


def permits(user, view) -> bool:
    """هل يحمل المستخدم صلاحية العرض؟ تُقرأ من محدِّده نفسه، فلا يفترق ما تعرضه الصفحة عمّا يفرضه الخادم."""
    return user.has_permission(view.required_permission)
