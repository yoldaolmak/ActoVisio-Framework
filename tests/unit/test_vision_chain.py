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


def test_context_independent_local_observation_payload_and_receipt(tmp_path, monkeypatch):
    import hashlib
    from PIL import Image
    from actovisio_framework.engine import vision_chain
    from actovisio_framework.core.media_quality import compare_visual_observation

    path = tmp_path / "misleading-airport.jpg"
    Image.new("RGB", (1200, 800), "blue").save(path)
    requests = []

    class Response:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(self.value).encode()

    class Opener:
        def open(self, request, timeout):
            requests.append(request)
            if request.full_url.endswith("/models"):
                return Response({"data": [{"id": "local-test"}]})
            return Response({"model": "local-test", "choices": [{"message": {"content": json.dumps({
                "visible_subjects": ["train", "platform"],
                "uncertain": ["station name"],
                "keywords": ["airport"],
            })}}]})

    monkeypatch.setattr(vision_chain.urllib.request, "build_opener", lambda *_args: Opener())
    with patch.object(vision_chain, "_analyze_gemini_flash") as remote:
        receipt = vision_chain.observe_local_image(str(path))
        remote.assert_not_called()
    assert receipt["status"] == "observed"
    assert receipt["model"] == "local-test"
    assert receipt["image_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert receipt["visible_subjects"] == ["train", "platform"]
    assert "airport" not in str(receipt)
    body = json.loads(requests[1].data)
    content = body["messages"][1]["content"]
    assert "airport" not in content[0]["text"]
    prefix, encoded = content[1]["image_url"]["url"].split(",", 1)
    assert prefix == "data:image/jpeg;base64"
    payload = base64.b64decode(encoded)
    assert hashlib.sha256(payload).hexdigest() == receipt["input_sha256"]
    assert max(Image.open(io.BytesIO(payload)).size) == 1024
    assert all(r.full_url.startswith("http://127.0.0.1:1234/") for r in requests)
    match = compare_visual_observation(receipt, "tren", image_sha256=receipt["image_sha256"])
    assert match["status"] == "anchor_match"
    missing = compare_visual_observation(receipt, "airport", image_sha256=receipt["image_sha256"])
    assert missing["status"] == "no_supported_anchor"
    assert compare_visual_observation(receipt, "tren", image_sha256="a" * 64)["status"] == "not_evaluable"


def test_local_observation_never_falls_back_or_accepts_invalid_input(tmp_path):
    from PIL import Image
    from actovisio_framework.engine import vision_chain

    invalid = tmp_path / "not-an-image.jpg"
    invalid.write_text("secret text", encoding="utf-8")
    valid = tmp_path / "image.png"
    Image.new("RGB", (20, 20), "white").save(valid)
    with patch.object(vision_chain, "_analyze_lm_studio", side_effect=RuntimeError("secret")) as local, \
            patch.object(vision_chain, "_analyze_gemini_flash") as remote:
        assert vision_chain.observe_local_image(str(invalid))["status"] == "not_evaluable"
        local.assert_not_called()
        result = vision_chain.observe_local_image(str(valid))
        assert result["status"] == "not_evaluable"
        assert "secret" not in str(result)
        remote.assert_not_called()


def test_uncertainty_is_not_positive_observation():
    from actovisio_framework.core.media_quality import compare_visual_observation, observation_subjects

    digest = "a" * 64
    receipt = {
        "status": "observed", "source": "lm_studio", "context_independent": True,
        "image_sha256": digest, "input_sha256": "b" * 64, "model": "local-test",
        "visible_subjects": ["train"], "uncertain": ["train"],
    }
    result = compare_visual_observation(receipt, "tren", image_sha256=digest)
    assert result["status"] == "no_supported_anchor"
    assert result["identity_verified"] is False
    with pytest.raises(ValueError):
        observation_subjects({"visible_subjects": ["train"], "uncertain": "unknown"})


def test_local_observation_transport_rejects_redirect():
    from actovisio_framework.engine.vision_chain import _NoLocalRedirect

    assert _NoLocalRedirect().redirect_request(None, None, 302, "", {}, "https://example.test") is None


@pytest.mark.parametrize("phrase", ["no train", "possibly a train", "platform without train", "not a train"])
def test_nonaffirmative_subject_is_not_positive_evidence(phrase):
    from actovisio_framework.core.media_quality import compare_visual_observation, observation_subjects

    digest = "a" * 64
    receipt = {
        "status": "observed", "source": "lm_studio", "context_independent": True,
        "image_sha256": digest, "input_sha256": "b" * 64, "model": "local-test",
        "visible_subjects": [phrase], "uncertain": [],
    }
    assert observation_subjects(receipt) == ([], [phrase])
    assert compare_visual_observation(receipt, "tren", image_sha256=digest)["status"] == "no_supported_anchor"


@pytest.mark.parametrize("field", ["input_sha256", "model"])
def test_incomplete_observation_receipt_is_not_evaluable(field):
    from actovisio_framework.core.media_quality import compare_visual_observation

    digest = "a" * 64
    receipt = {
        "status": "observed", "source": "lm_studio", "context_independent": True,
        "image_sha256": digest, "input_sha256": "b" * 64, "model": "local-test",
        "visible_subjects": ["train"], "uncertain": [],
    }
    del receipt[field]
    assert compare_visual_observation(receipt, "tren", image_sha256=digest)["status"] == "not_evaluable"


def test_local_observation_rejects_mismatched_model_response(tmp_path, monkeypatch):
    from PIL import Image
    from actovisio_framework.engine import vision_chain

    path = tmp_path / "image.png"
    Image.new("RGB", (20, 20), "white").save(path)

    class Response:
        def __init__(self, value):
            self.value = value

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def read(self):
            return json.dumps(self.value).encode()

    class Opener:
        def open(self, request, timeout):
            if request.full_url.endswith("/models"):
                return Response({"data": [{"id": "expected-model"}]})
            return Response({"model": "different-model", "choices": [{"message": {
                "content": '{"visible_subjects":["train"],"uncertain":[]}',
            }}]})

    monkeypatch.setattr(vision_chain.urllib.request, "build_opener", lambda *_args: Opener())
    assert vision_chain.observe_local_image(str(path))["status"] == "not_evaluable"
