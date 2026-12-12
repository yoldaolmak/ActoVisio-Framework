"""MIME types for CMS media uploads."""

import mimetypes


def upload_content_type(filename: str) -> str:
    """Recognize pipeline WebP output even without system MIME tables."""
    if filename.lower().endswith(".webp"):
        return "image/webp"
    return mimetypes.guess_type(filename)[0] or "application/octet-stream"
