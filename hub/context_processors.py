"""Template context processors for EduCycle."""
from django.conf import settings


def educycle_globals(request):
    return {
        'enable_public_demo': getattr(settings, 'ENABLE_PUBLIC_DEMO', True),
        'demo_cart_count': len(request.session.get('demo_cart', {})) if hasattr(request, 'session') else 0,
    }
