"""Settings for a small Django application on Foundry.

No database, sessions, accounts or admin: the application renders one page and
calls a model. Foundry's own sign-in decides who can open it.
"""

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# Nothing in this application is signed (no sessions, no forms that post), so a
# key made at start is enough and none is kept in the repository. If you add
# sessions or posted forms, read a fixed key from an environment variable here
# and add django.middleware.csrf.CsrfViewMiddleware below.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY") or secrets.token_urlsafe(50)

DEBUG = False

# Foundry's ingress is the only way in, and its health check calls the
# application by address, not by name.
ALLOWED_HOSTS = ["*"]

# Requests arrive over HTTPS at Foundry's ingress and over HTTP here.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

INSTALLED_APPS = ["webapp"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "webapp.urls"
WSGI_APPLICATION = "webapp.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    }
]
DATABASES = {}

USE_TZ = True
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
