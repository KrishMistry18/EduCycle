"""
WSGI config for EduCycle project.

Database migrations are intentionally NOT executed automatically on WSGI
startup or incoming requests. Run `python manage.py migrate` explicitly as
part of a controlled release step.
"""

import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'EduCycle.settings')

application = get_wsgi_application()
