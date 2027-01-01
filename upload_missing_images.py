import os
import sys
import django
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

if not os.environ.get('CLOUDINARY_URL', '').strip():
    sys.exit('ERROR: CLOUDINARY_URL environment variable is required before running this script.')

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'EduCycle.settings')
django.setup()

media_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'media', 'item_images')

for filename in os.listdir(media_dir):
    if filename.endswith(('.png', '.jpg', '.jpeg', '.webp')):
        filepath = os.path.join(media_dir, filename)
        storage_path = f"item_images/{filename}"

        with open(filepath, 'rb') as f:
            content = f.read()

        if default_storage.exists(storage_path):
            print(f"File {filename} already exists, skipping...")
            continue

        print(f"Uploading {filename} to Cloudinary...")
        default_storage.save(storage_path, ContentFile(content))
        print(f"Successfully uploaded {filename}!")

print("All missing images uploaded to Cloudinary!")
