"""
Django settings for EduCycle project.
Hardened configuration supporting local SQLite development,
Docker Compose PostgreSQL, and Vercel + Supabase PostgreSQL production.
"""

from datetime import timedelta
from pathlib import Path
import os
import secrets
import warnings

import dj_database_url
from django.core.exceptions import ImproperlyConfigured

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / '.env')
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent


def _split_env_list(name, default=''):
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(',') if item.strip()]


def _env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


# ─── Environment & Security ──────────────────────────────────
DEBUG = _env_bool('DEBUG', default=False)
IS_VERCEL = bool(os.environ.get('VERCEL') or os.environ.get('VERCEL_ENV'))
IS_PRODUCTION = IS_VERCEL or _env_bool('PRODUCTION', default=False)

_secret_key = os.environ.get('SECRET_KEY', '').strip()
if not _secret_key:
    if IS_PRODUCTION:
        raise ImproperlyConfigured(
            'SECRET_KEY environment variable must be set in production.'
        )
    # Ephemeral process-local key for local dev/tests only; never hardcoded.
    _secret_key = secrets.token_urlsafe(50)
    warnings.warn(
        'SECRET_KEY not set; using an ephemeral key for local/test execution. '
        'Set SECRET_KEY in .env for persistent local sessions.',
        RuntimeWarning,
    )
SECRET_KEY = _secret_key

_default_hosts = 'localhost,127.0.0.1,edu-cycle-five.vercel.app'
ALLOWED_HOSTS = _split_env_list('ALLOWED_HOSTS', _default_hosts)
_vercel_url = os.environ.get('VERCEL_URL', '').strip()
if _vercel_url and _vercel_url not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(_vercel_url)
# Allow Django test client host in local/test mode only
if not IS_PRODUCTION and 'testserver' not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append('testserver')

_default_csrf_origins = (
    'https://edu-cycle-five.vercel.app,'
    'http://localhost:3000,http://127.0.0.1:3000,'
    'http://localhost:8000,http://127.0.0.1:8000'
)
CSRF_TRUSTED_ORIGINS = _split_env_list('CSRF_TRUSTED_ORIGINS', _default_csrf_origins)
if _vercel_url:
    _vercel_origin = f'https://{_vercel_url}'
    if _vercel_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_vercel_origin)

# ─── Applications ─────────────────────────────────────────────
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'hub',
    'rest_framework',
    'corsheaders',
    'rest_framework_simplejwt',
    'django_filters',
    'storages',
]

# ─── Middleware ───────────────────────────────────────────────
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'EduCycle.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'hub.context_processors.educycle_globals',
            ],
        },
    },
]

WSGI_APPLICATION = 'EduCycle.wsgi.application'

# ─── Database ─────────────────────────────────────────────────
# Uses DATABASE_URL env var (Supabase/PostgreSQL) when provided.
# Falls back to local SQLite for development and isolated tests.
_db_url = os.environ.get('DATABASE_URL', '').strip()
if _db_url.startswith(('postgres://', 'postgresql://')):
    if '[YOUR-PASSWORD]' in _db_url or '[YOUR-PROJECT-REF]' in _db_url:
        raise ImproperlyConfigured(
            'DATABASE_URL still contains placeholder values. Replace them with real credentials.'
        )
    DATABASES = {
        'default': dj_database_url.parse(
            _db_url,
            # On serverless (Vercel) + Supabase, keep conn_max_age=0 so each
            # request closes its DB connection cleanly.
            conn_max_age=0,
            conn_health_checks=False,
            ssl_require=_env_bool('DB_SSL_REQUIRE', default=True),
        )
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

# ─── Password Validation & Hashing ────────────────────────────
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.BCryptSHA256PasswordHasher',
    'django.contrib.auth.hashers.ScryptPasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 8}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ─── Internationalisation ─────────────────────────────────────
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True

# ─── Static and Media Files ───────────────────────────────────
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'
SERVE_MEDIA = _env_bool('SERVE_MEDIA', default=True)

MAX_UPLOAD_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
ALLOWED_IMAGE_EXTENSIONS = ('.jpg', '.jpeg', '.png', '.webp')

STORAGES = {
    'default': {
        'BACKEND': 'django.core.files.storage.FileSystemStorage',
    },
    'staticfiles': {
        'BACKEND': 'whitenoise.storage.CompressedStaticFilesStorage',
    },
}

# Only enable Cloudinary if CLOUDINARY_URL is explicitly configured and package is available
CLOUDINARY_MEDIA_PREFIX = os.environ.get('CLOUDINARY_MEDIA_PREFIX', 'media').strip('/')
CLOUDINARY_ASSET_FOLDER = os.environ.get('CLOUDINARY_ASSET_FOLDER', 'media/item_images').strip('/')
CLOUDINARY_ALLOW_DELETE = _env_bool('CLOUDINARY_ALLOW_DELETE', default=False)
CLOUDINARY_REQUEST_TIMEOUT = int(os.environ.get('CLOUDINARY_REQUEST_TIMEOUT', '10'))
CLOUDINARY_STORAGE = {
    'PREFIX': f'{CLOUDINARY_MEDIA_PREFIX}/' if CLOUDINARY_MEDIA_PREFIX else '',
    'SECURE': True,
}

_cloudinary_url = os.environ.get('CLOUDINARY_URL', '').strip()
if _cloudinary_url:
    try:
        import cloudinary  # noqa: F401
        import cloudinary_storage  # noqa: F401
    except ImportError:
        warnings.warn(
            'CLOUDINARY_URL is set, but cloudinary_storage is not installed; '
            'falling back to local FileSystemStorage.',
            RuntimeWarning,
        )
    else:
        INSTALLED_APPS.append('cloudinary_storage')
        INSTALLED_APPS.append('cloudinary')
        STORAGES['default'] = {
            'BACKEND': 'hub.storage.DynamicFolderCloudinaryStorage',
        }

# ─── Default PK ───────────────────────────────────────────────
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ─── REST Framework ───────────────────────────────────────────
REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework_simplejwt.authentication.JWTAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20,
    'DEFAULT_FILTER_BACKENDS': [
        'django_filters.rest_framework.DjangoFilterBackend',
        'rest_framework.filters.SearchFilter',
        'rest_framework.filters.OrderingFilter',
    ],
    'DEFAULT_THROTTLE_CLASSES': [
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
    ],
    'DEFAULT_THROTTLE_RATES': {
        'anon': os.environ.get('DRF_THROTTLE_ANON', '60/min'),
        'user': os.environ.get('DRF_THROTTLE_USER', '120/min'),
        'auth': os.environ.get('DRF_THROTTLE_AUTH', '10/min'),
    },
    'DEFAULT_RENDERER_CLASSES': (
        ['rest_framework.renderers.JSONRenderer', 'rest_framework.renderers.BrowsableAPIRenderer']
        if DEBUG
        else ['rest_framework.renderers.JSONRenderer']
    ),
}

# ─── JWT ──────────────────────────────────────────────────────
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(minutes=30),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=7),
    'ROTATE_REFRESH_TOKENS': True,
    'BLACKLIST_AFTER_ROTATION': False,
    'UPDATE_LAST_LOGIN': True,
    'ALGORITHM': 'HS256',
    'SIGNING_KEY': SECRET_KEY,
    'AUTH_HEADER_TYPES': ('Bearer',),
    'USER_ID_FIELD': 'id',
    'USER_ID_CLAIM': 'user_id',
}

# ─── CORS ─────────────────────────────────────────────────────
# Explicitly allowlisted origins only (no wildcard *.vercel.app with credentials)
CORS_ALLOWED_ORIGINS = _split_env_list(
    'CORS_ALLOWED_ORIGINS',
    'https://edu-cycle-five.vercel.app,'
    'http://localhost:3000,http://127.0.0.1:3000,'
    'http://localhost:8000,http://127.0.0.1:8000'
)
CORS_ALLOW_CREDENTIALS = True

# ─── Cache ────────────────────────────────────────────────────
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
    }
}

# ─── Sessions & Security Headers ──────────────────────────────
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_AGE = 60 * 60 * 24 * 7  # 7 days max when remember_me is checked

_secure_cookies = IS_PRODUCTION or _env_bool('SECURE_COOKIES', default=False)
SESSION_COOKIE_SECURE = _secure_cookies
CSRF_COOKIE_SECURE = _secure_cookies

SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = 'strict-origin-when-cross-origin'
X_FRAME_OPTIONS = 'DENY'
# Vercel terminates SSL at the edge
SECURE_SSL_REDIRECT = False
if IS_PRODUCTION:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = False

# ─── Login ────────────────────────────────────────────────────
LOGIN_URL = '/login/'
LOGIN_REDIRECT_URL = '/profile/'

# ─── Email ────────────────────────────────────────────────────
EMAIL_BACKEND = os.environ.get(
    'EMAIL_BACKEND', 'django.core.mail.backends.console.EmailBackend'
)
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', 'noreply@educycle.local')

# ─── Payments ─────────────────────────────────────────────────
# Online providers fail closed when keys/SDKs/webhook secrets are missing.
PAYMENT_CURRENCY = 'INR'
STRIPE_PUBLISHABLE_KEY = os.environ.get('STRIPE_PUBLISHABLE_KEY', '').strip()
STRIPE_SECRET_KEY = os.environ.get('STRIPE_SECRET_KEY', '').strip()
STRIPE_WEBHOOK_SECRET = os.environ.get('STRIPE_WEBHOOK_SECRET', '').strip()
RAZORPAY_KEY_ID = os.environ.get('RAZORPAY_KEY_ID', '').strip()
RAZORPAY_KEY_SECRET = os.environ.get('RAZORPAY_KEY_SECRET', '').strip()
RAZORPAY_WEBHOOK_SECRET = os.environ.get('RAZORPAY_WEBHOOK_SECRET', '').strip()

# ─── Public Recruiter Demo ────────────────────────────────────
ENABLE_PUBLIC_DEMO = _env_bool('ENABLE_PUBLIC_DEMO', default=True)

# ─── Logging ──────────────────────────────────────────────────
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'concise': {
            'format': '[{levelname}] {name}: {message}',
            'style': '{',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'concise',
        },
    },
    'root': {
        'handlers': ['console'],
        'level': os.environ.get('LOG_LEVEL', 'INFO'),
    },
}
