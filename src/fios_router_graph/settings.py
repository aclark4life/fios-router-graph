"""Django settings for fios-router-graph.

Stores everything in MongoDB through django-mongodb-backend. Set MONGODB_URI
to choose the server; the `fios-router-graph` command starts a throwaway local
one with mongodb-runner when none is running.
"""

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent

SECRET_KEY = os.environ.get("FRG_SECRET_KEY", "django-insecure-fios-router-graph-dev-key")
DEBUG = os.environ.get("FRG_DEBUG", "1") == "1"
ALLOWED_HOSTS = os.environ.get("FRG_ALLOWED_HOSTS", "127.0.0.1,localhost").split(",")

INSTALLED_APPS = [
    # Django's own apps, with ObjectId primary keys instead of integers (see apps.py).
    "fios_router_graph.apps.MongoAdminConfig",
    "fios_router_graph.apps.MongoAuthConfig",
    "fios_router_graph.apps.MongoContentTypesConfig",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_mongodb_backend",
    "fios_router_graph.network",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "fios_router_graph.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "fios_router_graph.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django_mongodb_backend",
        "HOST": os.environ.get("MONGODB_URI", "mongodb://localhost:27017/"),
        "NAME": os.environ.get("FRG_DB_NAME", "fios_router_graph"),
    },
}

DATABASE_ROUTERS = ["django_mongodb_backend.routers.MongoRouter"]

# MongoDB documents are keyed by ObjectId, not an auto-incrementing integer.
DEFAULT_AUTO_FIELD = "django_mongodb_backend.fields.ObjectIdAutoField"

# Django's built-in migrations for these apps assume integer keys, so the
# project ships its own copies generated with ObjectId keys.
MIGRATION_MODULES = {
    "admin": "fios_router_graph.mongo_migrations.admin",
    "auth": "fios_router_graph.mongo_migrations.auth",
    "contenttypes": "fios_router_graph.mongo_migrations.contenttypes",
}

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("FRG_TIME_ZONE", "America/New_York")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
