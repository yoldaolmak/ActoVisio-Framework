"""CMS upload type remains correct on minimal systems."""

from unittest.mock import patch

from actovisio_framework.utils.media_type import upload_content_type


def test_webp_without_system_mime_database():
    with patch("actovisio_framework.utils.media_type.mimetypes.guess_type", return_value=(None, None)):
        assert upload_content_type("picture.webp") == "image/webp"
        assert upload_content_type("PICTURE.WEBP") == "image/webp"
        assert upload_content_type("unknown.bin") == "application/octet-stream"


def test_other_types_use_mime_detection():
    assert upload_content_type("picture.png") == "image/png"
    assert upload_content_type("picture.jpg") == "image/jpeg"
