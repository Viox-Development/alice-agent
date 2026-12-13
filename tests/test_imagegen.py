"""alice/imagegen.py and the generate_image tool, with fake image providers (no network)."""

from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import httpx
import pytest

from alice import imagegen

def _png() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, format="PNG")
    return buf.getvalue()


PNG = _png()


class Cfg:
    def __init__(self, keys, images=None):
        self.keys = keys
        self.data = {"images": images or {}}

    def providers(self):
        return {n: SimpleNamespace(api_keys=k) for n, k in self.keys.items()}


@pytest.fixture
def account(monkeypatch):
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acc1")


def client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_cloudflare_first_flux2_gets_a_form_with_the_size(account):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"result": {"image": base64.b64encode(PNG).decode()}})

    pic = imagegen.generate(Cfg({"cloudflare": ["t1"], "gemini": ["g1"]}), "  a  red boat ", "16:9",
                            client=client(handler))
    assert pic.provider == "cloudflare" and pic.data == PNG
    assert "/accounts/acc1/ai/run/@cf/black-forest-labs/flux-2-klein-4b" in str(seen[0].url)
    body = seen[0].content.decode("latin-1")
    assert seen[0].headers["content-type"].startswith("multipart/form-data")
    assert "a red boat" in body and "1360" in body and "768" in body
    assert seen[0].headers["authorization"] == "Bearer t1"


def test_an_older_cloudflare_model_gets_json(account):
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    cfg = Cfg({"cloudflare": ["t1"]}, {"cloudflare_model": "@cf/black-forest-labs/flux-1-schnell"})
    pic = imagegen.generate(cfg, "boat", client=client(handler))
    assert pic.ext == ".png" and seen[0]["prompt"] == "boat" and seen[0]["width"] == 1024


def test_a_refusing_provider_hands_over_and_every_gemini_key_is_tried(account):
    keys = []

    def handler(req):
        if "cloudflare" in req.url.host:
            return httpx.Response(429, json={"errors": [{"message": "daily limit"}]})
        keys.append(req.headers["x-goog-api-key"])
        if req.headers["x-goog-api-key"] == "free":
            return httpx.Response(429, json={"error": {"message": "quota"}})
        body = json.loads(req.content)
        assert body["generationConfig"]["imageConfig"] == {"aspectRatio": "16:9"}
        part = {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(PNG).decode()}}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "here"}, part]}}]})

    pic = imagegen.generate(Cfg({"cloudflare": ["t1"], "gemini": ["free", "paid"]}), "boat", "16:9",
                            client=client(handler))
    assert pic.provider == "gemini" and pic.ext == ".png" and keys == ["free", "paid"]


def test_all_failing_says_why_and_missing_setup_says_what_to_add(account, monkeypatch):
    def handler(req):
        return httpx.Response(429, json={"error": {"message": "quota"}})

    with pytest.raises(imagegen.ImageError, match="cloudflare: HTTP 429.*gemini: no image quota"):
        imagegen.generate(Cfg({"cloudflare": ["t"], "gemini": ["g"]}), "boat", client=client(handler))
    monkeypatch.delenv("CLOUDFLARE_ACCOUNT_ID")
    with pytest.raises(imagegen.ImageError, match="no image provider set up"):
        imagegen.generate(Cfg({"cloudflare": ["t"]}), "boat", client=client(handler))
    with pytest.raises(imagegen.ImageError, match="describe"):
        imagegen.generate(Cfg({"gemini": ["g"]}), "   ", client=client(handler))


def test_starting_pictures_go_to_flux2_as_files_but_not_to_flux1(account, tmp_path):
    ref = tmp_path / "cat.png"
    ref.write_bytes(PNG)
    old = Cfg({"cloudflare": ["t"]}, {"cloudflare_model": "@cf/black-forest-labs/flux-1-schnell"})
    with pytest.raises(imagegen.ImageError, match="needs FLUX.2"):
        imagegen.generate(old, "make it blue", refs=[ref], client=client(lambda r: None))
    seen = []

    def handler(req):
        seen.append(req.content)
        return httpx.Response(200, json={"result": {"image": base64.b64encode(PNG).decode()}})

    imagegen.generate(Cfg({"cloudflare": ["t"]}), "make it blue", refs=[ref, ref], client=client(handler))
    assert b'name="input_image_0"; filename="cat.png"' in seen[0] and b'name="input_image_1"' in seen[0]


def test_gemini_gets_the_picture_inline(tmp_path):
    ref = tmp_path / "cat.png"
    ref.write_bytes(PNG)

    def handler(req):
        parts = json.loads(req.content)["contents"][0]["parts"]
        assert parts[1]["inlineData"]["mimeType"] == "image/png"
        part = {"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(b"jpg").decode()}}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [part]}}]})

    pic = imagegen.generate(Cfg({"gemini": ["g"]}), "make it blue", refs=[ref], client=client(handler))
    assert pic.ext == ".jpg" and pic.provider == "gemini"


def test_save_names_the_file_after_the_prompt_and_never_overwrites(tmp_path):
    pic = imagegen.Picture(PNG, ".png", "cloudflare", "m")
    cfg = Cfg({}, {"folder": str(tmp_path / "pics")})
    a = imagegen.save(cfg, pic, "A red paper boat, on a lake!")
    b = imagegen.save(cfg, pic, "A red paper boat, on a lake!")
    assert a.name.startswith("a-red-paper-boat-on-a-") and a != b and b.read_bytes() == PNG


def test_the_tool_shows_the_picture_and_lists_it_in_create(account, tmp_path, monkeypatch):
    from alice import work
    from alice.tools.base import ToolContext, ToolError
    from alice.tools.images import GenerateImage

    recorded = []
    monkeypatch.setattr(work, "record_created", lambda files, sid="": recorded.extend(files))
    model = "@cf/black-forest-labs/flux-1-schnell"
    monkeypatch.setattr(imagegen, "generate", lambda cfg, p, a, refs: imagegen.Picture(PNG, ".png", "cloudflare", model))
    cfg = Cfg({}, {"folder": str(tmp_path)})
    cfg.agent = {}
    ctx = ToolContext(cwd=tmp_path, config=cfg)
    r = GenerateImage().run(ctx, "a boat", "16:9")
    assert r.files and r.files == recorded and r.images and "square" in r.text
    monkeypatch.setattr(imagegen, "generate", lambda *a: (_ for _ in ()).throw(imagegen.ImageError("no quota")))
    with pytest.raises(ToolError, match="no quota"):
        GenerateImage().run(ctx, "a boat")


def test_the_tool_reads_a_list_sent_as_json_text(tmp_path, monkeypatch):
    from alice import work
    from alice.tools.base import ToolContext
    from alice.tools.images import GenerateImage

    ref = tmp_path / "a b.png"
    ref.write_bytes(PNG)
    got = []
    monkeypatch.setattr(work, "record_created", lambda files, sid="": None)
    monkeypatch.setattr(imagegen, "generate",
                        lambda cfg, p, a, refs: got.append(refs) or imagegen.Picture(PNG, ".png", "cloudflare", "m"))
    cfg = Cfg({}, {"folder": str(tmp_path / "out")})
    cfg.agent = {}
    ctx = ToolContext(cwd=tmp_path, config=cfg)
    GenerateImage().run(ctx, "night", images=json.dumps([str(ref)]))
    GenerateImage().run(ctx, "night", images=str(ref))
    assert got == [[ref], [ref]]
