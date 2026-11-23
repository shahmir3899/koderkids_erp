import logging

from django.conf import settings
from supabase import create_client

logger = logging.getLogger(__name__)

STUDENT_IMAGES_BUCKET = "student-images"

# Supabase Storage's list() returns at most 100 entries unless told otherwise,
# sorted by name. Filenames start with the date, so a student with >100 photos
# silently lost their newest ones. Page through the whole folder instead.
_LIST_PAGE_SIZE = 1000


def list_storage_folder(supabase, bucket, folder_path):
    """Return every file in a Supabase Storage folder (all pages)."""
    files = []
    offset = 0
    while True:
        page = supabase.storage.from_(bucket).list(
            folder_path,
            {"limit": _LIST_PAGE_SIZE, "offset": offset, "sortBy": {"column": "name", "order": "asc"}},
        )
        if isinstance(page, dict):  # older client error shape — pass it through
            return page
        files.extend(page or [])
        if not page or len(page) < _LIST_PAGE_SIZE:
            return files
        offset += _LIST_PAGE_SIZE


def fetch_progress_images_for_student(student_id, month):
    """
    List a student's activity/progress images from Supabase Storage for a given
    month (YYYY-MM), returning signed URLs.

    Mirrors reports.views.get_student_progress_images' logic (same bucket, same
    month-prefix filtering, same 7-day signed URL expiry) so callers get an
    identical {"progress_images": [...]} shape. Kept here as a shared helper so
    new self-scoped endpoints don't have to duplicate this listing/signing logic.
    """
    supabase = create_client(settings.SUPABASE_URL, settings.SUPABASE_KEY)
    folder_path = f"{student_id}/"

    response = list_storage_folder(supabase, STUDENT_IMAGES_BUCKET, folder_path)

    if isinstance(response, dict) and "error" in response:
        logger.error(f"Supabase error listing images for student {student_id}: {response}")
        return None

    if not response:
        return []

    matching_files = [file for file in response if file.get("name", "").startswith(month)]
    if not matching_files:
        return []

    matching_images = []
    for file in matching_files:
        try:
            signed_url = supabase.storage.from_(STUDENT_IMAGES_BUCKET).create_signed_url(
                f"{folder_path}{file['name']}", 604800
            )
            matching_images.append(signed_url)
        except Exception as url_error:
            logger.error(f"Error creating signed URL for {file['name']}: {url_error}")

    return matching_images
