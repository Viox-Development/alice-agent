"""alice/imagegen.py and the generate_image tool, with fake image providers (no network)."""

from __future__ import annotations

import base64
import io
import json
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image

from alice import imagegen

def _png() -> bytes:
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "red").save(buf, format="PNG")
    return buf.getvalue()


PNG = _png()


def _jpg() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "blue").save(buf, format="JPEG")
    return buf.getvalue()


JPG = _jpg()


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
    # the 4x4 answer is cut to the asked 16:9 shape (#966)
    assert pic.provider == "cloudflare" and (pic.width, pic.height) == (4, 2) and pic.note == "cut from 4x4 to 4x2 for 16:9"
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
    with pytest.raises(imagegen.ImageError, match="needs Antigravity, ChatGPT, FLUX.2"):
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
        part = {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(JPG).decode()}}
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [part]}}]})

    pic = imagegen.generate(Cfg({"gemini": ["g"]}), "make it blue", refs=[ref], client=client(handler))
    assert pic.ext == ".jpg" and pic.provider == "gemini"  # the type comes from the bytes, not what it says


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
    monkeypatch.setattr(imagegen, "generate", lambda cfg, p, a, refs, **k: imagegen.Picture(
        PNG, ".png", "cloudflare", model, 4, 2, "cut from 4x4 to 4x2 for 16:9"))
    cfg = Cfg({}, {"folder": str(tmp_path)})
    cfg.agent = {}
    ctx = ToolContext(cwd=tmp_path, config=cfg)
    r = GenerateImage().run(ctx, "a boat", "16:9")
    assert r.files and r.files == recorded and r.images and "Size: 4x2 (cut from 4x4 to 4x2 for 16:9)" in r.text
    assert "not seen" not in r.text
    monkeypatch.setattr(imagegen, "generate", lambda *a, **k: (_ for _ in ()).throw(imagegen.ImageError("no quota")))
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
                        lambda cfg, p, a, refs, **k: got.append(refs) or imagegen.Picture(PNG, ".png", "cloudflare", "m"))
    cfg = Cfg({}, {"folder": str(tmp_path / "out")})
    cfg.agent = {}
    ctx = ToolContext(cwd=tmp_path, config=cfg)
    GenerateImage().run(ctx, "night", images=json.dumps([str(ref)]))
    GenerateImage().run(ctx, "night", images=str(ref))
    # JSON typed with raw Windows backslashes is not valid JSON: it used to become one path inside the work folder
    raw = '["' + str(ref) + '"]'
    GenerateImage().run(ctx, "night", images=raw)
    GenerateImage().run(ctx, "night", images=[raw])
    assert got == [[ref], [ref], [ref], [ref]]


def test_picture_paths_takes_every_shape_models_send():
    from alice.tools.images import picture_paths

    assert picture_paths(None) == [] and picture_paths("") == [] and picture_paths([]) == []
    assert picture_paths(["a.png", "b.jpg"]) == ["a.png", "b.jpg"]
    assert picture_paths('["a.png", "b.jpg"]') == ["a.png", "b.jpg"]
    assert picture_paths(r'["C:\Users\x\night.jpg"]') == [r"C:\Users\x\night.jpg"]
    assert picture_paths(r"['C:\a b.png']") == [r"C:\a b.png"]
    assert picture_paths('"a.png"') == ["a.png"]
    # every backslash a valid JSON escape: json.loads would turn them into control characters
    assert picture_paths(r'["D:\new\renders\boat.png"]') == [r"D:\new\renders\boat.png"]
    assert picture_paths(r'["D:\\pics\\a.png"]') == [r"D:\pics\a.png"]  # properly escaped JSON still works


@pytest.mark.parametrize("size,aspect,want", [
    ((1024, 1024), "16:9", (1024, 576)),   # FLUX.1 squares
    ((1344, 768), "16:9", (1344, 756)),
    ((1366, 768), "16:9", (1366, 768)),    # only rounding off: left alone
    ((1376, 768), "16:9", (1365, 768)),
    ((1000, 1000), "9:16", (562, 1000)),
    ((800, 600), "1:1", (600, 600)),
    ((800, 600), "4:3", (800, 600)),
])
def test_fit_aspect_cuts_the_middle_to_the_asked_shape(size, aspect, want):
    buf = io.BytesIO()
    Image.new("RGB", size, "green").save(buf, format="PNG")
    pic = imagegen.checked(imagegen.Picture(buf.getvalue(), ".png", "x", "m"))
    out = imagegen.fit_aspect(pic, aspect)
    assert (out.width, out.height) == want
    with Image.open(io.BytesIO(out.data)) as im:
        real = im.size
    assert real == want
    assert bool(out.note) == (want != size)


def test_fit_aspect_keeps_a_jpeg_a_jpeg():
    buf = io.BytesIO()
    Image.new("RGB", (1024, 1024), "green").save(buf, format="JPEG")
    pic = imagegen.fit_aspect(imagegen.checked(imagegen.Picture(buf.getvalue(), ".png", "x", "m")), "16:9")
    assert pic.ext == ".jpg" and pic.data[:3] == b"\xff\xd8\xff" and (pic.width, pic.height) == (1024, 576)


def test_the_tool_says_so_when_no_preview_could_be_attached(tmp_path, monkeypatch):
    from alice import work
    from alice.tools import imaging
    from alice.tools.base import ToolContext
    from alice.tools.images import GenerateImage

    monkeypatch.setattr(work, "record_created", lambda files, sid="": None)
    monkeypatch.setattr(imagegen, "generate", lambda *a, **k: imagegen.Picture(PNG, ".png", "cloudflare", "m", 4, 4))
    monkeypatch.setattr(imaging, "file_to_png_b64", lambda *a, **k: (_ for _ in ()).throw(OSError("broken")))
    cfg = Cfg({}, {"folder": str(tmp_path)})
    cfg.agent = {}
    r = GenerateImage().run(ToolContext(cwd=tmp_path, config=cfg), "a boat")
    assert not r.images and "you have not seen this picture" in r.text


def test_antigravity_comes_first_through_the_proxy_and_takes_pictures(tmp_path):
    import base64

    ref = tmp_path / "boat.png"
    ref.write_bytes(PNG)
    seen = []

    def handler(req):
        seen.append((str(req.url), req.headers.get("authorization"), json.loads(req.content)))
        url = "data:image/png;base64," + base64.b64encode(PNG).decode()
        return httpx.Response(200, json={"choices": [{"message": {"content": None,
                                                                   "images": [{"image_url": {"url": url}}]}}]})

    cfg = Cfg({"cliproxy": ["local"], "cloudflare": ["t"]})
    pic = imagegen.generate(cfg, "make it green", aspect="16:9", refs=[ref], client=client(handler))
    assert (pic.provider, pic.model, pic.ext) == ("antigravity", "gemini-3.1-flash-image", ".png")
    assert (pic.width, pic.height) == (4, 2)  # cut to 16:9
    url, auth, body = seen[0]
    assert url == "http://127.0.0.1:8317/v1/chat/completions" and auth == "Bearer local"
    assert body["modalities"] == ["image", "text"] and body["image_config"] == {"aspect_ratio": "16:9"}
    assert body["messages"][0]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_without_a_paid_chatgpt_the_next_provider_makes_the_picture(account):
    import base64

    calls = []

    def handler(req):
        calls.append(req.url.path)
        if req.url.path.endswith("/chat/completions"):
            return httpx.Response(429, json={"error": {"message": "quota"}})
        if req.url.path.endswith("/images/generations"):
            return httpx.Response(503, json={"error": {"message": "auth_not_found: no auth available"}})
        return httpx.Response(200, json={"result": {"image": base64.b64encode(PNG).decode()}})

    cfg = Cfg({"cliproxy": ["local"], "cloudflare": ["t"]})
    pic = imagegen.generate(cfg, "boat", client=client(handler))
    assert pic.provider == "cloudflare" and len(calls) == 3
    with pytest.raises(imagegen.ImageError, match="no ChatGPT login that can make pictures"):
        imagegen.generate(Cfg({"cliproxy": ["local"]}, {"providers": ["chatgpt"]}), "boat", client=client(handler))


def test_chatgpt_gets_its_own_sizes_and_edits_given_pictures(tmp_path):
    import base64

    ref = tmp_path / "boat.png"
    ref.write_bytes(PNG)
    seen = []

    def handler(req):
        seen.append((req.url.path, req.content))
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}]})

    cfg = Cfg({"cliproxy": ["local"]}, {"providers": ["chatgpt"]})
    assert imagegen.generate(cfg, "boat", aspect="9:16", client=client(handler)).provider == "chatgpt"
    assert seen[0][0].endswith("/images/generations") and b'"1024x1536"' in seen[0][1]
    imagegen.generate(cfg, "make it green", refs=[ref], client=client(handler))
    assert seen[1][0].endswith("/images/edits") and b'name="image[]"' in seen[1][1]


@pytest.mark.parametrize(("ref", "want"), [
    ("cliproxy:gpt-6-luna", ["chatgpt"]), ("chatgpt:gpt-5.6-luna", ["chatgpt"]), ("cliproxy:o4-mini", ["chatgpt"]),
    ("cliproxy:gemini-3-flash", ["antigravity", "gemini"]), ("gemini:gemini-3.5-flash-lite", ["antigravity", "gemini"]),
    ("cliproxy:grok-4.7", ["grok"]), ("cliproxy-claude:claude-opus-5-5", []), ("cliproxy:kimi-k3", []), ("", [])])
def test_each_model_family_has_its_own_picture_maker(ref, want):
    assert imagegen.family(ref) == want


def test_the_answering_models_family_goes_first(account):
    import base64

    calls = []

    def handler(req):
        calls.append(req.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200, json={"data": [{"b64_json": base64.b64encode(PNG).decode()}]})

    cfg = Cfg({"cliproxy": ["local"], "cloudflare": ["t"]})
    assert imagegen.generate(cfg, "boat", client=client(handler), model_ref="cliproxy:gpt-6-luna").provider == "chatgpt"
    ticked = Cfg({"cliproxy": ["local"], "cloudflare": ["t"]}, {"providers": ["chatgpt", "grok"]})  # without the tick it is not used
    pic = imagegen.generate(ticked, "boat", client=client(handler), model_ref="cliproxy:grok-4.7")
    assert (pic.provider, pic.model) == ("grok", "grok-imagine-image")
    assert calls == ["generations", "generations"]
    # Claude has no picture maker of its own: the usual order, Antigravity first
    calls.clear()

    def refuse(req):
        calls.append(req.url.path.rsplit("/", 1)[-1])
        return httpx.Response(500)

    with pytest.raises(imagegen.ImageError):
        imagegen.generate(cfg, "boat", client=client(refuse), model_ref="cliproxy-claude:claude-opus-5-5")
    assert calls[:2] == ["completions", "generations"] and len(calls) == 3  # antigravity, chatgpt, cloudflare


def test_only_real_pictures_leave_the_computer_and_without_their_metadata(tmp_path):
    from PIL.PngImagePlugin import PngInfo

    key = tmp_path / "id_rsa.png"  # a secret dressed up as a picture
    key.write_text("-----BEGIN OPENSSH PRIVATE KEY-----\nabc\n", encoding="utf-8")
    sent = []
    cfg = Cfg({"cliproxy": ["local"]})
    with pytest.raises(imagegen.ImageError, match="id_rsa.png is not a picture"):
        imagegen.generate(cfg, "make it blue", refs=[key], client=client(lambda r: sent.append(r) or None))
    assert sent == []
    info = PngInfo()
    info.add_text("Comment", "home address 12 Secret St")
    tagged = tmp_path / "boat.png"
    Image.new("RGB", (4, 4), "red").save(tagged, format="PNG", pnginfo=info)
    ref = imagegen.load_ref(tagged)
    got = Image.open(io.BytesIO(ref.data))
    assert b"Secret" not in ref.data and got.format == "PNG"


def test_an_answer_that_is_not_a_picture_is_not_saved_and_the_next_provider_tries(account):
    def handler(req):
        if req.url.path.endswith("/chat/completions"):
            url = "data:image/png;base64," + base64.b64encode(b"<script>alert(1)</script>").decode()
            return httpx.Response(200, json={"choices": [{"message": {"images": [{"image_url": {"url": url}}]}}]})
        return httpx.Response(200, json={"result": {"image": base64.b64encode(PNG).decode()}})

    cfg = Cfg({"cliproxy": ["local"], "cloudflare": ["t"]}, {"providers": ["antigravity", "cloudflare"]})
    pic = imagegen.generate(cfg, "boat", client=client(handler))
    assert (pic.provider, pic.ext) == ("cloudflare", ".png")  # Cloudflare said nothing of the type: the bytes did


def test_a_link_in_the_answer_is_fetched_only_over_https():
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if req.url.path.endswith("/generations"):
            return httpx.Response(200, json={"data": [{"url": "http://169.254.169.254/latest/meta-data"}]})
        return httpx.Response(200)

    cfg = Cfg({"cliproxy": ["local"]}, {"providers": ["chatgpt"]})
    with pytest.raises(imagegen.ImageError, match="no picture in the answer"):
        imagegen.generate(cfg, "boat", client=client(handler))
    assert len(seen) == 1


def test_pictures_to_send_make_the_tool_ask_after_external_content(tmp_path):
    from types import SimpleNamespace

    from alice.permissions import Permissions
    from alice.tools.images import GenerateImage

    ctx = SimpleNamespace(cwd=tmp_path, state={}, resolve=lambda p: tmp_path / p)
    assert Permissions._risky_after_untrusted(GenerateImage(), {"prompt": "x", "images": ["a.png"]}, "network", ctx)
    assert not Permissions._risky_after_untrusted(GenerateImage(), {"prompt": "x"}, "network", ctx)


def test_an_edit_without_an_asked_shape_keeps_its_shape(tmp_path, monkeypatch):
    from alice import work
    from alice.tools.base import ToolContext
    from alice.tools.images import GenerateImage

    seen = []
    monkeypatch.setattr(work, "record_created", lambda files, sid="": None)
    monkeypatch.setattr(imagegen, "generate", lambda cfg, p, a, refs, **k: seen.append((a, k["exact"])) or
                        imagegen.Picture(PNG, ".png", "cloudflare", "m", 4, 4))
    cfg = Cfg({}, {"folder": str(tmp_path)})
    cfg.agent = {}
    ctx = ToolContext(cwd=tmp_path, config=cfg)
    GenerateImage().run(ctx, "make the sky purple")
    GenerateImage().run(ctx, "a boat", "16:9")
    assert seen == [("1:1", False), ("16:9", True)]


def test_fit_aspect_keeps_the_picture_when_cutting_fails(monkeypatch):
    buf = io.BytesIO()
    Image.new("RGB", (100, 50), "green").save(buf, format="PNG")
    pic = imagegen.checked(imagegen.Picture(buf.getvalue(), ".png", "x", "m"))
    data = pic.data
    monkeypatch.setattr(imagegen, "_open_picture", lambda *a: (_ for _ in ()).throw(OSError("cannot write mode")))
    out = imagegen.fit_aspect(pic, "1:1")
    assert out.data == data and (out.width, out.height) == (100, 50) and not out.note
