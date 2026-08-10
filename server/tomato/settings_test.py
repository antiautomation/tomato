# Settings for the test suite: sqlite + in-memory backends, so tests run without
# postgres, redis, or docker.
import os
import tempfile


os.environ.setdefault("SECRET_KEY", "test-only-secret-key")

from .settings import *  # noqa: E402, F401, F403


# The dev container mounts a DEBUG=1 .env; tests must not pick up debug-toolbar
# (pytest-django forces DEBUG=False, leaving the toolbar half-configured)
DEBUG = False
INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "debug_toolbar"]  # noqa: F405
# debug-toolbar is half-configured under forced DEBUG=False; DBNotifyMiddleware
# publishes request-batched db-change notifications straight to redis
MIDDLEWARE = [mw for mw in MIDDLEWARE if "debug_toolbar" not in mw and "DBNotifyMiddleware" not in mw]  # noqa: F405


# apps.py mkdirs under MEDIA_ROOT at startup; /serve isn't writable outside the container
MEDIA_ROOT = tempfile.mkdtemp(prefix="tomato-test-media-")
STATIC_ROOT = tempfile.mkdtemp(prefix="tomato-test-static-")


DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
# Canonical zone name -- minimal tzdata installs lack the legacy US/* aliases
TIME_ZONE = "America/Los_Angeles"
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
# constance rejects local-memory caches (not cross-process)
CONSTANCE_DATABASE_CACHE_BACKEND = None
# The production huey class grabs a redis connection pool at instantiation
HUEY = {"huey_class": "huey.MemoryHuey", "immediate": True, "name": "tomato-test"}
