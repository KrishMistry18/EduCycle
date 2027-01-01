"""
URL configuration for EduCycle project.
"""
from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path
from django.views.static import serve

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', include('hub.urls')),
]

# Serve bundled media assets only in local development or when explicitly opted in.
# Production deployments should use persistent object storage (e.g. Cloudinary).
if settings.DEBUG or getattr(settings, 'SERVE_MEDIA', False):
    urlpatterns += [
        re_path(r'^media/(?P<path>.*)$', serve, {'document_root': settings.MEDIA_ROOT}),
    ]
