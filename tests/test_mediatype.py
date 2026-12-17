"""Pictures are labelled by their bytes, not by where they came from (#966)."""

from __future__ import annotations

import base64
import io

from PIL import Image

from alice import mediatype
from alice.providers import anthropic_api


def _b64(fmt: str) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, format=fmt)
    return base64.b64encode(buf.getvalue()).decode()


JPEG, PNG, GIF, WEBP = _b64("JPEG"), _b64("PNG"), _b64("GIF"), _b64("WEBP")


def test_sniff_reads_the_magic_bytes():
    assert mediatype.sniff_b64(JPEG) == "image/jpeg"
    assert mediatype.sniff_b64(PNG) == "image/png"
    assert mediatype.sniff_b64(GIF) == "image/gif"
    assert mediatype.sniff_b64(WEBP) == "image/webp"
    assert mediatype.sniff_b64(base64.b64encode(b"%PDF-1.7 hello").decode()) == ""
    assert mediatype.sniff_b64("") == "" and mediatype.sniff_b64("!!!not base64!!!") == ""


def test_data_url_uses_the_real_type():
    assert mediatype.data_url(JPEG).startswith("data:image/jpeg;base64,")
    assert mediatype.data_url(PNG).startswith("data:image/png;base64,")
    assert mediatype.data_url("AAAA").startswith("data:image/png;base64,")  # unknown: the fallback


def test_a_jpeg_labelled_png_is_relabelled_and_the_history_is_not_touched():
    wrong = f"data:image/png;base64,{JPEG}"
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": [{"type": "text", "text": "look"},
                                         {"type": "image_url", "image_url": {"url": wrong, "detail": "auto"}}]},
            {"role": "tool", "content": [{"type": "image", "data": JPEG, "mimeType": "image/png"}]},
            {"role": "user", "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{PNG}"}}]}]
    out = mediatype.fix_messages(msgs)
    assert out[1]["content"][1]["image_url"] == {"url": f"data:image/jpeg;base64,{JPEG}", "detail": "auto"}
    assert out[2]["content"][0]["mimeType"] == "image/jpeg"
    assert out[0] is msgs[0] and out[3] is msgs[3]  # nothing to fix: the same object
    assert msgs[1]["content"][1]["image_url"]["url"] == wrong  # the caller's copy is unchanged
    assert mediatype.fix_data_url("https://x/y.png") == "https://x/y.png"


def test_claude_gets_the_type_from_the_bytes():
    block = anthropic_api._image_block(f"data:image/png;base64,{JPEG}")
    assert block and block["source"]["media_type"] == "image/jpeg"
    blocks = anthropic_api._tool_result_content([{"type": "image", "data": JPEG, "mimeType": "image/png"}])
    assert isinstance(blocks, list) and blocks[0]["source"]["media_type"] == "image/jpeg"


def test_type_mismatch_errors_are_told_apart():
    claude = ("messages.564.content.1.image.source.base64: The image was specified using the image/png media type, "
              "but the image appears to be a image/jpeg image")
    assert mediatype.is_type_mismatch(claude)
    assert not mediatype.is_type_mismatch("this model does not support image input")
    assert not mediatype.is_type_mismatch("MIME type image/heic does not match the allowed types")


def _png(w: int, h: int) -> str:
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, format="PNG")
    return base64.b64encode(buf.getvalue()).decode()


def _size(b64: str) -> tuple[int, int]:
    with Image.open(io.BytesIO(base64.b64decode(b64))) as im:
        return im.size


def test_pictures_are_fitted_to_the_api_limits():
    """#1211: one 430x9000 full-page screenshot over Claude's 8000 px limit cost the model its vision for the day."""
    tall, small = _png(430, 9000), _png(100, 100)
    msgs = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{tall}"}},
                                         {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{small}"}}]},
            {"role": "tool", "content": [{"type": "image", "data": tall, "mimeType": "image/png"}]}]
    out = mediatype.fit_messages(msgs)
    first = out[0]["content"][0]["image_url"]["url"]
    assert max(_size(first.partition(",")[2])) <= mediatype.MAX_SIDE
    assert out[0]["content"][1] is msgs[0]["content"][1]  # already fits: untouched
    assert max(_size(out[1]["content"][0]["data"])) <= mediatype.MAX_SIDE  # MCP image parts too
    assert msgs[0]["content"][0]["image_url"]["url"].endswith(tall)  # the caller's history is not rewritten
    plain = [{"role": "user", "content": "no pictures"}]
    assert mediatype.fit_messages(plain)[0] is plain[0]


def test_many_pictures_get_the_smaller_limit():
    many = [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": f"data:image/png;base64,{_png(2500, 40)}"}}
                                         for _ in range(mediatype.MANY_IMAGES + 1)]}]
    out = mediatype.fit_messages(many)
    assert max(_size(out[0]["content"][0]["image_url"]["url"].partition(",")[2])) <= mediatype.MAX_SIDE_MANY


def test_size_errors_are_told_apart():
    assert mediatype.is_size_error("messages.328.content.2.image.source.base64.data: At least one of the image "
                                   "dimensions exceed max allowed size: 8000 pixels")
    assert mediatype.is_size_error('{"error_code":"image_dimensions_too_large"}')
    assert mediatype.is_size_error("image exceeds 5 MB maximum")
    assert not mediatype.is_size_error("this model does not support image input")
