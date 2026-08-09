# Settings for the test suite: sqlite + in-memory backends, so tests run without
# postgres, redis, or docker.
import os


os.environ.setdefault("SECRET_KEY", "test-only-secret-key")

from .settings import *  # noqa: E402, F401, F403


DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
# Canonical zone name -- minimal tzdata installs lack the legacy US/* aliases
TIME_ZONE = "America/Los_Angeles"
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
# constance rejects local-memory caches (not cross-process)
CONSTANCE_DATABASE_CACHE_BACKEND = None
# The production huey class grabs a redis connection pool at instantiation
HUEY = {"huey_class": "huey.MemoryHuey", "immediate": True, "name": "tomato-test"}
