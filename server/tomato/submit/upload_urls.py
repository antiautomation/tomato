from functools import wraps

from django.core.exceptions import PermissionDenied
from django.urls import path

from constance import config

from django_file_form.tus import views as tus_views


def upload_allowed(view):
    # FILE_FORM_MUST_LOGIN can't be used here: submitters sign in with just an
    # email-verified session, not a Django user. This gate keeps the temporary
    # upload endpoints closed to everyone else.
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        is_submitter = config.ENABLE_USER_SUBMIT and request.session.get("logged_in_email")
        if not (request.user.is_authenticated or is_submitter):
            raise PermissionDenied()
        return view(request, *args, **kwargs)

    return wrapped


urlpatterns = [
    path("", upload_allowed(tus_views.start_upload), name="tus_upload"),
    path("<str:resource_id>", upload_allowed(tus_views.handle_upload), name="tus_upload_chunks"),
]
