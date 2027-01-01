"""
Custom Django storage backend for Cloudinary Dynamic Folders mode.

Designed for least-privilege API keys (Media Library User + folder-level
Contributor role scoped to `media/item_images`), without requiring Master
Admin permissions, asset overwrites, or deletion privileges.
"""
import logging
import os
import re
import uuid

import cloudinary
import cloudinary.exceptions
import cloudinary.uploader
import requests
from django.conf import settings
from django.utils.deconstruct import deconstructible
from cloudinary_storage.storage import MediaCloudinaryStorage

logger = logging.getLogger(__name__)

_SAFE_STEM_RE = re.compile(r'[^A-Za-z0-9_-]+')


@deconstructible
class DynamicFolderCloudinaryStorage(MediaCloudinaryStorage):
    """
    Uploads assets using Cloudinary's Dynamic Folders parameters:
    - `asset_folder`: explicit destination folder (default `media/item_images`)
    - `use_asset_folder_as_public_id_prefix=True`: preserves `media/item_images/...` public IDs
    - `unique_filename=True` + UUID suffix: prevents filename collisions
    - `overwrite=False`: never overwrites existing assets (compatible with Contributor role)

    URL generation preserves existing DB references:
    - Absolute HTTP(S) URLs are returned verbatim
    - Already-prefixed `media/...` public IDs are never double-prefixed
    - Relative `item_images/...` paths receive the `media/` prefix
    - Bare root-level public IDs (no `/`) are preserved without prepending `media/`
    """

    def _get_prefix(self):
        raw = getattr(settings, 'CLOUDINARY_MEDIA_PREFIX', None)
        if raw is None:
            raw = getattr(settings, 'MEDIA_URL', 'media/')
        normalized = str(raw).replace('\\', '/').strip('/')
        return f'{normalized}/' if normalized else ''

    def _get_default_asset_folder(self):
        raw = getattr(settings, 'CLOUDINARY_ASSET_FOLDER', 'media/item_images')
        return str(raw).replace('\\', '/').strip('/')

    def _get_asset_folder(self, name):
        normalized = self._normalise_name(name).lstrip('/')
        folder = os.path.dirname(normalized).strip('/')
        if not folder:
            return self._get_default_asset_folder()
        prefix = self._get_prefix()
        if prefix and (f'{folder}/' == prefix or folder.startswith(prefix)):
            return folder
        return f'{prefix}{folder}' if prefix else folder

    def _unique_public_id_stem(self, name):
        base = os.path.basename(self._normalise_name(name))
        stem = os.path.splitext(base)[0]
        safe_stem = _SAFE_STEM_RE.sub('_', stem).strip('_-')[:40]
        suffix = uuid.uuid4().hex[:12]
        return f'{safe_stem}_{suffix}' if safe_stem else uuid.uuid4().hex

    def _prepend_prefix(self, name):
        if not name:
            return ''
        normalized = self._normalise_name(name)
        if normalized.startswith(('http://', 'https://')):
            return normalized
        normalized = normalized.lstrip('/')
        prefix = self._get_prefix()
        if prefix and normalized.startswith(prefix):
            return normalized
        # Preserve legacy assets stored directly at Cloudinary root (no directory separator)
        if '/' not in normalized:
            return normalized
        return f'{prefix}{normalized}' if prefix else normalized

    def _upload(self, name, content):
        asset_folder = self._get_asset_folder(name)
        public_id_stem = self._unique_public_id_stem(name)
        options = {
            'asset_folder': asset_folder,
            'use_asset_folder_as_public_id_prefix': True,
            'public_id': public_id_stem,
            'unique_filename': True,
            'overwrite': False,
            'resource_type': self._get_resource_type(name),
            'tags': self.TAG,
        }
        try:
            response = cloudinary.uploader.upload(content, **options)
        except cloudinary.exceptions.Error as exc:
            logger.error(
                'Cloudinary upload failed for asset_folder=%s: %s',
                asset_folder,
                exc,
            )
            raise
        if not isinstance(response, dict) or not response.get('public_id'):
            raise RuntimeError('Cloudinary upload response did not include a public_id.')
        return response

    def _save(self, name, content):
        normalized = self._normalise_name(name)
        if content is None or getattr(content, 'size', None) == 0:
            raise ValueError('Cannot upload an empty file to Cloudinary.')
        if hasattr(content, 'seek'):
            content.seek(0)
        response = self._upload(normalized, content)
        return response['public_id']

    def _get_url(self, name):
        if not name:
            return ''
        normalized = self._normalise_name(name)
        if normalized.startswith(('http://', 'https://')):
            return normalized
        resolved = self._prepend_prefix(normalized)
        resource = cloudinary.CloudinaryResource(
            resolved,
            default_resource_type=self._get_resource_type(resolved),
        )
        return resource.build_url(secure=True)

    def exists(self, name):
        url = self.url(name)
        if not url:
            return False
        timeout = getattr(settings, 'CLOUDINARY_REQUEST_TIMEOUT', 10)
        try:
            response = requests.head(url, timeout=timeout)
        except requests.RequestException as exc:
            logger.warning('Cloudinary exists() request failed: %s', exc.__class__.__name__)
            raise RuntimeError('Unable to check asset existence on Cloudinary.') from exc
        if response.status_code == 404:
            return False
        if response.status_code == 200:
            return True
        logger.warning('Cloudinary exists() returned unexpected HTTP %s', response.status_code)
        raise RuntimeError(f'Unexpected HTTP {response.status_code} checking Cloudinary asset.')

    def delete(self, name):
        if not getattr(settings, 'CLOUDINARY_ALLOW_DELETE', False):
            logger.info(
                'Skipping Cloudinary delete for %s (CLOUDINARY_ALLOW_DELETE is False).',
                name,
            )
            return False
        try:
            response = cloudinary.uploader.destroy(
                self._prepend_prefix(name),
                invalidate=True,
                resource_type=self._get_resource_type(name),
            )
            return response.get('result') == 'ok'
        except cloudinary.exceptions.Error as exc:
            logger.error('Cloudinary delete failed: %s', exc)
            return False

    def listdir(self, path):
        raise NotImplementedError(
            'Listing Cloudinary folders via Admin API is disabled for least-privilege '
            'Media Library User keys.'
        )
