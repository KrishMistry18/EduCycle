"""Security validators for uploaded files and user inputs."""
import os
import uuid
from django.conf import settings
from django.core.exceptions import ValidationError
from PIL import Image, UnidentifiedImageError


MAX_UPLOAD_IMAGE_BYTES = getattr(settings, 'MAX_UPLOAD_IMAGE_BYTES', 5 * 1024 * 1024)
ALLOWED_IMAGE_EXTENSIONS = getattr(
    settings, 'ALLOWED_IMAGE_EXTENSIONS', ('.jpg', '.jpeg', '.png', '.webp')
)
ALLOWED_IMAGE_FORMATS = {'JPEG', 'PNG', 'WEBP'}


def validate_uploaded_image(uploaded_file):
    """Validate extension, size, and actual decoded image format."""
    if not uploaded_file:
        return uploaded_file

    # Check if already persisted FieldFile without a new upload
    if not hasattr(uploaded_file, 'content_type') and not hasattr(uploaded_file, 'temporary_file_path'):
        return uploaded_file

    if uploaded_file.size > MAX_UPLOAD_IMAGE_BYTES:
        raise ValidationError('Image file size must be 5 MB or smaller.')

    ext = os.path.splitext(uploaded_file.name or '')[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValidationError(
            f'Unsupported image format ({ext or "unknown"}). Allowed: JPG, JPEG, PNG, WEBP.'
        )

    pos = uploaded_file.tell() if hasattr(uploaded_file, 'tell') else 0
    try:
        img = Image.open(uploaded_file)
        img.verify()
        if (img.format or '').upper() not in ALLOWED_IMAGE_FORMATS:
            raise ValidationError('Uploaded file is not a supported JPG, PNG, or WEBP image.')
    except (UnidentifiedImageError, OSError, ValueError):
        raise ValidationError('Uploaded file is not a valid image.')
    finally:
        if hasattr(uploaded_file, 'seek'):
            uploaded_file.seek(pos)

    return uploaded_file


def safe_item_image_upload_to(instance, filename):
    """Generate a non-user-controlled random filename under item_images/."""
    ext = os.path.splitext(filename or '')[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        ext = '.png'
    return f'item_images/{uuid.uuid4().hex}{ext}'
