"""Making pictures from a description (the generate_image tool and Create's Image kind).

Providers are tried in the order of [images] providers; one without a key is skipped, and one that refuses (no quota,
a filter, a network error) hands over to the next:
- antigravity: Gemini's image model through the Claude Code proxy (CLIProxyAPI) and the user's Antigravity
  login: no API key or billing, the subscription's quota. Follows the aspect ratio, changes given pictures.
- chatgpt: gpt-image through the same proxy and a ChatGPT (Codex) login. Image making needs a paid ChatGPT plan: on a
  free account Codex's server drops the image tool from the request (tried 2026-12-14, Codex's own headers too) and the
  proxy answers "auth_not_found"; the next provider takes over.
- grok: Grok Imagine through the proxy and an xAI login; used only when a Grok model is chosen (or listed here).

The model chosen to answer goes first with its own family's maker (GPT -> chatgpt, Gemini -> antigravity then gemini,
Grok -> grok); a model with no picture maker of its own (Claude, Kimi...) keeps the order above.
- cloudflare: Workers AI, FLUX.2 [klein] 4B by default. Free within Cloudflare's daily allowance; needs
  CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (the same as the chat provider). Follows the aspect ratio and can
  change up to 4 pictures it is given (FLUX.2 takes them as input_image_0..3). An older model (flux-1-schnell,
  lucid-origin) gets a JSON body instead; FLUX.1 makes squares only and takes no pictures.
- gemini: Gemini's image models (gemini-3.1-flash-image...). They need a key with billing on (the free tier has no
  image quota: it answers 429) and cost per picture.
Every key of a provider is tried (GEMINI_API_KEY, GEMINI_API_KEY_2...): one with billing may sit among free ones."""

from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

DEFAULTS: dict[str, Any] = {
    "providers": ["antigravity", "chatgpt", "cloudflare", "gemini"],
    "antigravity_model": "gemini-3.1-flash-image",
    "chatgpt_model": "gpt-image-2.6",
    "grok_model": "grok-imagine-image",
    "cloudflare_model": "@cf/black-forest-labs/flux-2-klein-4b",
    "gemini_model": "gemini-3.1-flash-image",
    "folder": "~/Pictures/ALICE",
}
ASPECTS = ("1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3")
# about one megapixel, sides in multiples of 16 (what FLUX wants)
SIZES = {"1:1": (1024, 1024), "16:9": (1360, 768), "9:16": (768, 1360), "4:3": (1152, 864), "3:4": (864, 1152),
         "3:2": (1248, 832), "2:3": (832, 1248)}
MAX_PROMPT = 2000  # Cloudflare's FLUX takes at most 2048 characters
MAX_REF_BYTES = 8 * 1024 * 1024
MAX_OUT_BYTES = 40 * 1024 * 1024  # a picture coming back; more is not a picture
MAX_PIXELS = 40_000_000  # past this a "picture" is a decompression bomb
PICTURE_FORMATS = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp", "GIF": ".gif", "BMP": ".bmp"}


@dataclass
class Ref:
    """A picture to start from, checked and re-encoded: only real pixels leave the computer, not the file."""
    name: str
    data: bytes  # PNG
    mime: str = "image/png"


def _open_picture(data: bytes, what: str) -> Any:
    """The bytes as a checked PIL image (a real picture of a known kind and a sane size), or ImageError."""
    import io

    from PIL import Image, UnidentifiedImageError

    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in PICTURE_FORMATS:
            raise ImageError(f"{what} is not a PNG, JPEG, WebP, GIF or BMP picture")
        if im.width * im.height > MAX_PIXELS:
            raise ImageError(f"{what} is too large ({im.width}x{im.height})")
        im.verify()  # a broken or crafted file stops here
        im = Image.open(io.BytesIO(data))
        im.load()
        return im
    except ImageError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, Image.DecompressionBombError) as e:
        raise ImageError(f"{what} is not a picture") from e


def load_ref(p: Path) -> Ref:
    """A picture the user wants changed. Anything else (a key file, a document) is refused before it can be sent to an
    image provider; the picture is sent re-encoded as PNG, so its metadata (GPS, camera, comments) stays home."""
    import io

    if not p.is_file():
        raise ImageError(f"no such picture: {p}")
    if p.stat().st_size > MAX_REF_BYTES:
        raise ImageError(f"picture too large (8 MB at most): {p.name}")
    im = _open_picture(p.read_bytes(), p.name)
    im = im.convert("RGBA" if "A" in im.getbands() or im.mode == "P" else "RGB")
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return Ref(p.stem + ".png", buf.getvalue())


def checked(pic: "Picture") -> "Picture":
    """A provider's answer is saved only when it is a real picture; its file type comes from its bytes."""
    if len(pic.data) > MAX_OUT_BYTES:
        raise ImageError(f"{pic.provider}: the answer is too large to be a picture")
    im = _open_picture(pic.data, f"{pic.provider}'s answer")
    pic.ext = PICTURE_FORMATS[str(im.format)]
    pic.width, pic.height = im.size
    return pic


def fit_aspect(pic: "Picture", aspect: str) -> "Picture":
    """The picture cut to the exact shape asked for. FLUX.1 makes only squares, and the others' "16:9" is 1344x768 or
    1376x768 (#966): the middle part with the asked ratio is kept, and pic.note says what was done."""
    if aspect not in ASPECTS or not pic.width or not pic.height:
        return pic
    rw, rh = (int(x) for x in aspect.split(":"))
    w, h = pic.width, pic.height
    if abs((w * rh) / (h * rw) - 1) <= 0.005:  # only rounding off: left as it is, not re-encoded
        return pic
    if w * rh > h * rw:  # too wide: cut the sides
        nw, nh = round(h * rw / rh), h
    else:  # too tall: cut top and bottom
        nw, nh = w, round(w * rh / rw)
    import io

    try:
        im = _open_picture(pic.data, "the picture")
        left, top = (w - nw) // 2, (h - nh) // 2
        im = im.crop((left, top, left + nw, top + nh))
        buf = io.BytesIO()
        if pic.ext == ".jpg":
            im.convert("RGB").save(buf, format="JPEG", quality=95)
            ext = ".jpg"
        else:
            im.convert("RGBA" if "A" in im.getbands() else "RGB").save(buf, format="PNG")
            ext = ".png"
    except Exception:  # noqa: BLE001 - a picture already made is kept as it came, not thrown away
        return pic
    pic.data, pic.ext = buf.getvalue(), ext
    pic.note = f"cut from {w}x{h} to {nw}x{nh} for {aspect}"
    pic.width, pic.height = nw, nh
    return pic


class ImageError(RuntimeError):
    pass


@dataclass
class Picture:
    data: bytes
    ext: str  # ".png" / ".jpg"
    provider: str
    model: str
    width: int = 0
    height: int = 0
    note: str = ""  # what was done to it after it came back (cut to the asked shape)


def settings(cfg: Any) -> dict[str, Any]:
    data = getattr(cfg, "data", None) or {}
    return {**DEFAULTS, **(data.get("images") or {})}


def _keys(cfg: Any, provider: str) -> list[str]:
    try:
        pc = cfg.providers().get(provider)
    except Exception:  # noqa: BLE001 - a broken provider table: no keys
        return []
    return list(pc.api_keys) if pc is not None else []


def _account() -> str:
    import os

    return os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()


def _proxy(cfg: Any) -> tuple[str, str] | None:
    """The Claude Code proxy's address and local key, when it is set up."""
    try:
        pc = cfg.providers().get("cliproxy")
    except Exception:  # noqa: BLE001
        return None
    keys = list(getattr(pc, "api_keys", None) or []) if pc is not None else []
    if not keys:
        return None
    return str(getattr(pc, "base_url", "") or "http://127.0.0.1:8317/v1").rstrip("/"), keys[0]


def available(cfg: Any) -> list[str]:
    """The providers in the configured order that have what they need (keys, Cloudflare's account id)."""
    out = []
    for name in settings(cfg)["providers"]:
        if name == "cloudflare" and _keys(cfg, "cloudflare") and _account():
            out.append(name)
        elif name == "gemini" and _keys(cfg, "gemini"):
            out.append(name)
        elif name in ("antigravity", "chatgpt", "grok") and _proxy(cfg):
            out.append(name)
    return out


def _short(r: httpx.Response) -> str:
    try:
        d = r.json()
        msg = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else None
        msg = msg or "; ".join(str(e.get("message")) for e in (d.get("errors") or []) if isinstance(e, dict))
    except ValueError:
        msg = r.text
    return f"HTTP {r.status_code}: {' '.join(str(msg or '').split())[:200]}"


def _cloudflare(cfg: Any, prompt: str, aspect: str, refs: list[Ref], client: httpx.Client) -> Picture:
    model = str(settings(cfg)["cloudflare_model"])
    url = f"https://api.cloudflare.com/client/v4/accounts/{_account()}/ai/run/{model}"
    w, h = SIZES.get(aspect, SIZES["1:1"])
    multipart = "flux-2" in model  # FLUX.2 on Workers AI takes a form (and the pictures as files)
    last = ""
    for key in _keys(cfg, "cloudflare"):
        auth = {"Authorization": f"Bearer {key}"}
        if multipart:
            form: dict[str, Any] = {"prompt": (None, prompt[:MAX_PROMPT]), "width": (None, str(w)),
                                    "height": (None, str(h))}
            for k, p in enumerate(refs[:4]):
                form[f"input_image_{k}"] = (p.name, p.data, p.mime)
            r = client.post(url, files=form, headers=auth)
        else:
            r = client.post(url, json={"prompt": prompt[:MAX_PROMPT], "width": w, "height": h, "steps": 4},
                            headers=auth)
        if r.status_code == 200:
            ctype = r.headers.get("content-type", "")
            if ctype.startswith("image/"):  # some models answer with the picture itself
                return Picture(r.content, ".png" if "png" in ctype else ".jpg", "cloudflare", model)
            img = ((r.json() or {}).get("result") or {}).get("image")
            if img:
                return Picture(base64.b64decode(img), ".jpg", "cloudflare", model)
            last = "no picture in the answer"
            continue
        last = _short(r)
    raise ImageError(f"cloudflare: {last}")


def _data_url(p: Ref) -> str:
    return f"data:{p.mime};base64,{base64.b64encode(p.data).decode('ascii')}"


def _decode_url(url: str) -> tuple[bytes, str]:
    head, _, data = url.partition(",")
    return base64.b64decode(data), ".jpg" if "jpeg" in head or "jpg" in head else ".png"


def _antigravity(cfg: Any, prompt: str, aspect: str, refs: list[Ref], client: httpx.Client) -> Picture:
    """Gemini's image model through the proxy's chat endpoint: the picture comes back in message.images."""
    base, key = _proxy(cfg) or ("", "")
    model = str(settings(cfg)["antigravity_model"])
    content: Any = prompt
    if refs:
        content = [{"type": "text", "text": prompt}] + [{"type": "image_url", "image_url": {"url": _data_url(p)}}
                                                         for p in refs[:4]]
    body: dict[str, Any] = {"model": model, "messages": [{"role": "user", "content": content}],
                            "modalities": ["image", "text"]}
    if aspect in ASPECTS:
        body["image_config"] = {"aspect_ratio": aspect}
    r = client.post(f"{base}/chat/completions", json=body, headers={"Authorization": f"Bearer {key}"})
    if r.status_code != 200:
        raise ImageError(f"antigravity: {_short(r)}")
    choices = (r.json() or {}).get("choices") or []
    msg = (choices[0].get("message") or {}) if choices else {}
    for img in msg.get("images") or []:
        url = str(((img or {}).get("image_url") or {}).get("url") or "")
        if url.startswith("data:"):
            data, ext = _decode_url(url)
            return Picture(data, ext, "antigravity", model)
    said = " ".join(str(msg.get("content") or "").split())[:160]
    raise ImageError(f"antigravity: no picture in the answer{': ' + said if said else ''}")


CHATGPT_SIZES = {"1:1": "1024x1024", "16:9": "1536x1024", "4:3": "1536x1024", "3:2": "1536x1024",
                 "9:16": "1024x1536", "3:4": "1024x1536", "2:3": "1024x1536"}


def _chatgpt(cfg: Any, prompt: str, aspect: str, refs: list[Ref], client: httpx.Client,
             name: str = "chatgpt") -> Picture:
    """gpt-image (or Grok Imagine) through the proxy's OpenAI images endpoints (edits when there are pictures)."""
    base, key = _proxy(cfg) or ("", "")
    model = str(settings(cfg)[f"{name}_model"])
    size = CHATGPT_SIZES.get(aspect, "1024x1024")
    auth = {"Authorization": f"Bearer {key}"}
    if refs:
        files = [("image[]", (p.name, p.data, p.mime)) for p in refs[:4]]
        r = client.post(f"{base}/images/edits", data={"model": model, "prompt": prompt, "size": size, "n": "1"},
                        files=files, headers=auth)
    else:
        r = client.post(f"{base}/images/generations", json={"model": model, "prompt": prompt, "size": size, "n": 1,
                                                             "response_format": "b64_json"}, headers=auth)
    if r.status_code != 200:
        msg = _short(r)
        if "auth_not_found" in msg:
            msg = ("no ChatGPT login that can make pictures (it needs a paid plan)" if name == "chatgpt"
                   else "no login that can make pictures")
        raise ImageError(f"{name}: {msg}")
    for it in (r.json() or {}).get("data") or []:
        if it.get("b64_json"):
            return Picture(base64.b64decode(it["b64_json"]), ".png", name, model)
        if str(it.get("url") or "").startswith("data:"):
            data, ext = _decode_url(it["url"])
            return Picture(data, ext, name, model)
        if str(it.get("url") or "").startswith("https://"):  # a link only over https, and only a picture's size
            data = b""
            with client.stream("GET", str(it["url"])) as got:
                if got.status_code != 200:
                    continue
                for chunk in got.iter_bytes():
                    data += chunk
                    if len(data) > MAX_OUT_BYTES:
                        raise ImageError(f"{name}: the picture behind the link is too large")
            return Picture(data, ".png", name, model)
    raise ImageError(f"{name}: no picture in the answer")


def _takes_pictures(cfg: Any, name: str) -> bool:
    return name != "cloudflare" or "flux-2" in str(settings(cfg)["cloudflare_model"])


def _gemini(cfg: Any, prompt: str, aspect: str, refs: list[Ref], client: httpx.Client) -> Picture:
    model = str(settings(cfg)["gemini_model"])
    parts: list[dict[str, Any]] = [{"text": prompt}]
    for p in refs:
        parts.append({"inlineData": {"mimeType": p.mime, "data": base64.b64encode(p.data).decode("ascii")}})
    gen: dict[str, Any] = {"responseModalities": ["IMAGE"]}
    if aspect in ASPECTS:
        gen["imageConfig"] = {"aspectRatio": aspect}
    body = {"contents": [{"parts": parts}], "generationConfig": gen}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    last = ""
    for key in _keys(cfg, "gemini"):
        r = client.post(url, json=body, headers={"x-goog-api-key": key})
        if r.status_code != 200:
            last = _short(r)
            if r.status_code in (429, 403, 401):
                last = last if r.status_code != 429 else "no image quota on this key (image models need billing)"
            continue
        cands = (r.json() or {}).get("candidates") or []
        for part in ((cands[0].get("content") or {}).get("parts") or []) if cands else []:
            blob = part.get("inlineData") or part.get("inline_data")
            if blob and blob.get("data"):
                mime = str(blob.get("mimeType") or blob.get("mime_type") or "image/png")
                return Picture(base64.b64decode(blob["data"]), ".jpg" if "jpeg" in mime else ".png", "gemini", model)
        reason = (cands[0].get("finishReason") if cands else None) or "no picture in the answer"
        last = str(reason)
    raise ImageError(f"gemini: {last}")


def family(ref: str) -> list[str]:
    """The picture makers of the answering model's own family, best first ("cliproxy:gpt-6-luna" -> ["chatgpt"])."""
    provider, _sep, model = str(ref or "").partition(":")
    name = f"{provider} {model}".lower()
    if re.search(r"\b(gpt|o\d|codex|chatgpt)", name):
        return ["chatgpt"]
    if re.search(r"gemini|antigravity", name):
        return ["antigravity", "gemini"]
    if "grok" in name or "xai" in name:
        return ["grok"]
    return []


def generate(cfg: Any, prompt: str, aspect: str = "1:1", refs: list[Path] | None = None,
             client: httpx.Client | None = None, model_ref: str = "", exact: bool = True) -> Picture:
    """Make a picture. model_ref is the model answering now: its own family's maker is tried first. exact: cut the
    answer to the asked shape (fit_aspect)."""
    prompt = " ".join(str(prompt or "").split())[:MAX_PROMPT]
    if not prompt:
        raise ImageError("describe the picture")
    refs = [load_ref(p) for p in (refs or [])[:4]]
    order = available(cfg)
    first = [n for n in family(model_ref) if n in order]  # only a service the user ticked
    order = first + [n for n in order if n not in first]
    if refs:  # FLUX.1 and the like take no pictures
        order = [n for n in order if _takes_pictures(cfg, n)]
        if not order:
            raise ImageError("changing a picture needs Antigravity, ChatGPT, FLUX.2 on Cloudflare or Gemini")
    if not order:
        raise ImageError("no image provider set up: sign in to Antigravity or ChatGPT in the Claude Code proxy, or add "
                         "CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (free) or a GEMINI_API_KEY with billing on, "
                         "in Settings > Keys")
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
    errors = []
    try:
        for name in order:
            try:
                if name == "antigravity":
                    return fit_aspect(checked(_antigravity(cfg, prompt, aspect, refs, client)), aspect if exact else "")
                if name in ("chatgpt", "grok"):
                    return fit_aspect(checked(_chatgpt(cfg, prompt, aspect, refs, client, name)), aspect if exact else "")
                if name == "cloudflare":
                    return fit_aspect(checked(_cloudflare(cfg, prompt, aspect, refs, client)), aspect if exact else "")
                return fit_aspect(checked(_gemini(cfg, prompt, aspect, refs, client)), aspect if exact else "")
            except ImageError as e:
                errors.append(str(e))
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
                errors.append(f"{name}: {type(e).__name__}: {e}"[:240])
    finally:
        if own:
            client.close()
    raise ImageError("could not make the picture. " + " | ".join(errors))


def save(cfg: Any, pic: Picture, prompt: str, folder: str | Path | None = None) -> Path:
    """Write the picture to the images folder (~/Pictures/ALICE): a name from the prompt and the time, never over
    another file."""
    root = Path(str(folder or settings(cfg)["folder"])).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    words = re.findall(r"[^\W_]+", prompt.lower())[:6]
    stem = "-".join(words)[:48].strip("-") or "image"
    stem = f"{stem}-{time.strftime('%Y%m%d-%H%M%S')}"
    p = root / f"{stem}{pic.ext}"
    k = 2
    while p.exists():
        p = root / f"{stem}-{k}{pic.ext}"
        k += 1
    p.write_bytes(pic.data)
    return p
