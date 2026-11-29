"""Unit tests for the vision_chain multi-provider vision client."""
from __future__ import annotations

import json
import base64
import io
from unittest.mock import patch

import pytest


def test_parse_json_from_text_json_block():
    from actovisio_framework.engine.vision_chain import _parse_json_from_text
    text = '```json\n{"alt": "test", "title": "t"}\n```'
    result = _parse_json_from_text(text)
    assert result["alt"] == "test"


def test_parse_json_from_text_bare_json():
    from actovisio_framework.engine.vision_chain import _parse_json_from_text
    text = 'Some text {"alt": "coast", "title": "Sea"} more text'
    result = _parse_json_from_text(text)
    assert result["alt"] == "coast"


def test_parse_json_from_text_raises_on_no_json():
    from actovisio_framework.engine.vision_chain import _parse_json_from_text
    with pytest.raises(ValueError, match="No JSON found"):
        _parse_json_from_text("no json here at all")


def test_has_any_vision_source_with_gemini_key():
    from actovisio_framework.engine.vision_chain import has_any_vision_source
    with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key-123"}), \
            patch("actovisio_framework.engine.vision_chain.urllib.request.urlopen", side_effect=OSError):
        assert has_any_vision_source() is True


def test_has_any_vision_source_with_lm_studio_running():
    from actovisio_framework.engine.vision_chain import has_any_vision_source
    with patch.dict("os.environ", {"GEMINI_API_KEY": ""}), \
            patch("actovisio_framework.engine.vision_chain.urllib.request.urlopen"):
        assert has_any_vision_source() is True


def test_has_any_vision_source_false_when_nothing_configured():
    from actovisio_framework.engine.vision_chain import has_any_vision_source
    with patch.dict("os.environ", {"GEMINI_API_KEY": ""}), \
            patch("actovisio_framework.engine.vision_chain.urllib.request.urlopen", side_effect=OSError):
        assert has_any_vision_source() is False


def test_analyze_gemini_flash_raises_without_key():
    from actovisio_framework.engine.vision_chain import _analyze_gemini_flash
    with patch.dict("os.environ", {"GEMINI_API_KEY": ""}):
        with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
            _analyze_gemini_flash("photo.jpg", "Istanbul", {})


def test_analyze_lm_studio_raises_when_unreachable(tmp_path):
    from actovisio_framework.engine.vision_chain import _analyze_lm_studio
    with patch("actovisio_framework.engine.vision_chain.urllib.request.urlopen", side_effect=OSError("refused")):
        with pytest.raises(RuntimeError, match="not running or unreachable"):
            _analyze_lm_studio("photo.jpg", "Istanbul", {})


def test_lm_studio_uses_template_output_budget(tmp_path):
    from actovisio_framework.engine.vision_chain import _analyze_lm_studio
    from actovisio_framework.vision_templates import MINIMAL

    image = tmp_path / "photo.jpg"
    image.write_bytes(b"jpeg-bytes")
    captured = {}

    class Response:
        def __init__(self, payload):
            self.payload = payload

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(self.payload).encode()

    def fake_urlopen(request, timeout):
        if "models" in request.full_url:
            return Response({"data": [{"id": "local-vision"}]})
        captured.update(json.loads(request.data))
        return Response({"choices": [{"message": {"content": '{"alt":"short"}'}}]})

    with patch("actovisio_framework.engine.vision_chain.urllib.request.urlopen", side_effect=fake_urlopen):
        result = _analyze_lm_studio(str(image), "Istanbul", {}, template=MINIMAL)

    assert result["alt"] == "short"
    assert captured["max_tokens"] == MINIMAL.max_output_tokens
    url = captured["messages"][1]["content"][1]["image_url"]["url"]
    assert url == "data:image/jpeg;base64," + base64.b64encode(b"jpeg-bytes").decode()


def test_gemini_image_payload_is_downscaled_for_token_budget(tmp_path):
    from PIL import Image

    from actovisio_framework.engine.vision_chain import _image_b64, VISION_MAX_IMAGE_SIDE

    image = tmp_path / "large.jpg"
    Image.new("RGB", (2400, 1600), "white").save(image)

    encoded, mime = _image_b64(str(image), max_side=VISION_MAX_IMAGE_SIDE)
    decoded = Image.open(io.BytesIO(base64.b64decode(encoded)))

    assert mime == "image/jpeg"
    assert max(decoded.size) == VISION_MAX_IMAGE_SIDE


def test_vision_chain_raises_when_all_providers_fail(tmp_path):
    """All providers fail -> RuntimeError listing each failure."""
    from actovisio_framework.engine.vision_chain import analyze_image_vision_chain
    fake_img = tmp_path / "test.jpg"
    fake_img.write_bytes(b"fake")

    with patch("actovisio_framework.engine.vision_chain._analyze_lm_studio", side_effect=RuntimeError("not running")), \
            patch("actovisio_framework.engine.vision_chain._analyze_gemini_flash", side_effect=RuntimeError("no key")):
        with pytest.raises(RuntimeError, match="every vision provider was tried"):
            analyze_image_vision_chain(str(fake_img), location_hint="test", post_context={})


def test_vision_chain_returns_first_success(tmp_path):
    """The first successful provider's result is returned; later ones are skipped."""
    from actovisio_framework.engine.vision_chain import analyze_image_vision_chain
    fake_img = tmp_path / "test.jpg"
    fake_img.write_bytes(b"fake")

    expected = {"alt": "test alt", "title": "T", "caption": "C", "description": "D", "keywords": ["k"]}
    with patch("actovisio_framework.engine.vision_chain._analyze_lm_studio", side_effect=RuntimeError("not running")), \
            patch("actovisio_framework.engine.vision_chain._analyze_gemini_flash", return_value=dict(expected)) as mock_gemini:
        result = analyze_image_vision_chain(str(fake_img), location_hint="test", post_context={})

    assert result["source"] == "gemini_flash"
    assert result["alt"] == "test alt"
    mock_gemini.assert_called_once()


def test_vision_chain_prefers_lm_studio_when_available(tmp_path):
    """LM Studio is tried first; if it succeeds, Gemini is never called."""
    from actovisio_framework.engine.vision_chain import analyze_image_vision_chain
    fake_img = tmp_path / "test.jpg"
    fake_img.write_bytes(b"fake")

    expected = {"alt": "local alt", "title": "T", "caption": "C", "description": "D", "keywords": ["k"]}
    with patch("actovisio_framework.engine.vision_chain._analyze_lm_studio", return_value=dict(expected)), \
            patch("actovisio_framework.engine.vision_chain._analyze_gemini_flash") as mock_gemini:
        result = analyze_image_vision_chain(str(fake_img), location_hint="test", post_context={})

    assert result["source"] == "lm_studio"
    mock_gemini.assert_not_called()


def _visual_receipt(payload, **overrides):
    import hashlib

    return {
        "provider": "test-visual-adapter", "model": "test-model",
        "receipt_id": "test-receipt", "input_sha256": hashlib.sha256(payload).hexdigest(),
        "visible_subjects": ["train", "platform"], "uncertain": ["station name"],
        **overrides,
    }


def test_explicit_observer_receives_only_pixels_and_fixed_prompt(tmp_path):
    import hashlib
    from PIL import Image
    from actovisio_framework.engine import vision_chain
    from actovisio_framework.core.media_quality import compare_visual_observation

    path = tmp_path / "misleading-airport.jpg"
    Image.new("RGB", (1200, 800), "blue").save(path, comment=b"private article title")
    captured = []

    def observer(payload, mime, prompt):
        captured.append((payload, mime, prompt))
        return _visual_receipt(payload, keywords=["airport"])

    with patch.object(vision_chain, "_analyze_lm_studio") as legacy_local, \
            patch.object(vision_chain, "_analyze_gemini_flash") as legacy_remote:
        receipt = vision_chain.observe_image(str(path), observer=observer)
        legacy_local.assert_not_called()
        legacy_remote.assert_not_called()
    assert len(captured) == 1
    payload, mime, prompt = captured[0]
    assert mime == "image/jpeg"
    assert "airport" not in prompt and "private article title" not in prompt
    assert b"private article title" not in payload
    assert max(Image.open(io.BytesIO(payload)).size) == 1024
    assert receipt["status"] == "observed"
    assert receipt["image_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert receipt["input_sha256"] == hashlib.sha256(payload).hexdigest()
    assert receipt["receipt_id"] == "test-receipt"
    assert "airport" not in str(receipt)
    assert receipt["identity_verified"] is False
    match = compare_visual_observation(receipt, "tren", image_sha256=receipt["image_sha256"])
    assert match["status"] == "anchor_match"
    missing = compare_visual_observation(receipt, "airport", image_sha256=receipt["image_sha256"])
    assert missing["status"] == "no_supported_anchor"
    assert compare_visual_observation(receipt, "tren", image_sha256="a" * 64)["status"] == "not_evaluable"


def test_no_implicit_model_or_fallback(tmp_path):
    from PIL import Image
    from actovisio_framework.engine import vision_chain

    path = tmp_path / "image.png"
    Image.new("RGB", (20, 20), "white").save(path)
    calls = []

    def unavailable(payload, mime, prompt):
        calls.append(payload)
        raise RuntimeError("secret provider detail")

    with patch.object(vision_chain, "_analyze_lm_studio") as legacy_local, \
            patch.object(vision_chain, "_analyze_gemini_flash") as legacy_remote:
        missing = vision_chain.observe_image(str(path))
        assert missing["error_type"] == "visual_observer_not_configured"
        failed = vision_chain.observe_image(str(path), observer=unavailable)
        assert failed["status"] == "not_evaluable"
        assert "secret provider detail" not in str(failed)
        legacy_local.assert_not_called()
        legacy_remote.assert_not_called()
    assert len(calls) == 1


@pytest.mark.parametrize("field,value", [
    ("input_sha256", "a" * 64), ("model", None), ("provider", ""), ("receipt_id", ""),
])
def test_invalid_upstream_observation_is_not_evaluable(tmp_path, field, value):
    from PIL import Image
    from actovisio_framework.engine.vision_chain import observe_image

    path = tmp_path / "image.png"
    Image.new("RGB", (20, 20), "white").save(path)

    def observer(payload, mime, prompt):
        return _visual_receipt(payload, **{field: value})

    result = observe_image(str(path), observer=observer)
    assert result["status"] == "not_evaluable"
    assert "visible_subjects" not in result


def test_invalid_file_never_reaches_observer(tmp_path):
    from unittest.mock import Mock
    from actovisio_framework.engine.vision_chain import observe_image

    path = tmp_path / "not-an-image.jpg"
    path.write_text("private data")
    observer = Mock()
    assert observe_image(str(path), observer=observer)["status"] == "not_evaluable"
    observer.assert_not_called()


@pytest.mark.parametrize("phrase", ["no train", "possibly a train", "platform without train", "not a train"])
def test_nonaffirmative_subject_is_not_positive_evidence(phrase):
    from actovisio_framework.core.media_quality import compare_visual_observation, observation_subjects

    digest = "a" * 64
    receipt = {
        **_visual_receipt(b"test", visible_subjects=[phrase], uncertain=[]),
        "status": "observed", "source": "test-visual-adapter", "context_independent": True,
        "image_sha256": digest,
    }
    assert observation_subjects(receipt) == ([], [phrase])
    assert compare_visual_observation(receipt, "tren", image_sha256=digest)["status"] == "no_supported_anchor"


def test_uncertain_subject_is_not_positive_evidence():
    from actovisio_framework.core.media_quality import compare_visual_observation

    digest = "a" * 64
    receipt = {
        **_visual_receipt(b"test", visible_subjects=["train"], uncertain=["train"]),
        "status": "observed", "source": "test-visual-adapter", "context_independent": True,
        "image_sha256": digest,
    }
    assert compare_visual_observation(receipt, "tren", image_sha256=digest)["status"] == "no_supported_anchor"


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
def test_observation_discards_source_metadata_but_preserves_visible_orientation(tmp_path, format):
    from PIL import Image, PngImagePlugin
    from actovisio_framework.engine.vision_chain import observe_image

    marker = "source-only-private-metadata"
    image = Image.new("RGB", (40, 20), "red")
    image.paste("blue", (0, 0, 20, 20))
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = marker
    path = tmp_path / ("source." + format.lower())
    options = {"exif": exif.tobytes()}
    if format == "PNG":
        info = PngImagePlugin.PngInfo()
        info.add_text("Description", marker)
        options["pnginfo"] = info
    elif format == "JPEG":
        options["comment"] = marker.encode()
    else:
        options["xmp"] = marker.encode()
    image.save(path, format=format, **options)
    assert marker.encode() in path.read_bytes()
    captured = []

    def observer(payload, mime, prompt):
        captured.append(payload)
        return _visual_receipt(payload)

    receipt = observe_image(str(path), observer=observer)
    assert receipt["status"] == "observed"
    assert len(captured) == 1
    assert marker.encode() not in captured[0]
    with Image.open(io.BytesIO(captured[0])) as decoded:
        assert decoded.size == (20, 40)
        assert not decoded.getexif()
        assert not any(k in decoded.info for k in ("comment", "exif", "xmp", "icc_profile"))
        top = decoded.getpixel((10, 5))
        bottom = decoded.getpixel((10, 35))
        assert top[2] > top[0] and bottom[0] > bottom[2]
