"""Making pictures from a description (the generate_image tool and Create's Image kind).

Providers are tried in the order of [images] providers; one without a key is skipped, and one that refuses (no quota,
a filter, a network error) hands over to the next:
- cloudflare: Workers AI, FLUX.2 [klein] 4B by default. Free within Cloudflare's daily allowance; needs
  CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (the same as the chat provider). Follows the aspect ratio and can
  change up to 4 pictures it is given (FLUX.2 takes them as input_image_0..3). An older model (flux-1-schnell,
  lucid-origin) gets a JSON body instead; FLUX.1 makes squares only and takes no pictures.
- gemini: Gemini's image models (gemini-3.1-flash-image...). They need a key with billing on (the free tier has no
  image quota: it answers 429) and cost per picture.
Every key of a provider is tried (GEMINI_API_KEY, GEMINI_API_KEY_2...): one with billing may sit among free ones."""

from __future__ import annotations

import base64
import mimetypes
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

DEFAULTS: dict[str, Any] = {
    "providers": ["cloudflare", "gemini"],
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


class ImageError(RuntimeError):
    pass


@dataclass
class Picture:
    data: bytes
    ext: str  # ".png" / ".jpg"
    provider: str
    model: str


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


def available(cfg: Any) -> list[str]:
    """The providers in the configured order that have what they need (keys, Cloudflare's account id)."""
    out = []
    for name in settings(cfg)["providers"]:
        if name == "cloudflare" and _keys(cfg, "cloudflare") and _account():
            out.append(name)
        elif name == "gemini" and _keys(cfg, "gemini"):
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


def _cloudflare(cfg: Any, prompt: str, aspect: str, refs: list[Path], client: httpx.Client) -> Picture:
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
                form[f"input_image_{k}"] = (p.name, p.read_bytes(), mimetypes.guess_type(p.name)[0] or "image/png")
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


def _takes_pictures(cfg: Any, name: str) -> bool:
    return name == "gemini" or "flux-2" in str(settings(cfg)["cloudflare_model"])


def _gemini(cfg: Any, prompt: str, aspect: str, refs: list[Path], client: httpx.Client) -> Picture:
    model = str(settings(cfg)["gemini_model"])
    parts: list[dict[str, Any]] = [{"text": prompt}]
    for p in refs:
        mime = mimetypes.guess_type(p.name)[0] or "image/png"
        parts.append({"inlineData": {"mimeType": mime, "data": base64.b64encode(p.read_bytes()).decode("ascii")}})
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


def generate(cfg: Any, prompt: str, aspect: str = "1:1", refs: list[Path] | None = None,
             client: httpx.Client | None = None) -> Picture:
    prompt = " ".join(str(prompt or "").split())
    if not prompt:
        raise ImageError("describe the picture")
    refs = list(refs or [])
    for p in refs:
        if not p.is_file():
            raise ImageError(f"no such picture: {p}")
        if p.stat().st_size > MAX_REF_BYTES:
            raise ImageError(f"picture too large (8 MB at most): {p.name}")
    order = available(cfg)
    if refs:  # FLUX.1 and the like take no pictures
        order = [n for n in order if _takes_pictures(cfg, n)]
        if not order:
            raise ImageError("changing a picture needs FLUX.2 on Cloudflare or Gemini's image model")
    if not order:
        raise ImageError("no image provider set up: add CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN (free) or a "
                         "GEMINI_API_KEY with billing on, in Settings > Keys")
    own = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(120.0, connect=15.0))
    errors = []
    try:
        for name in order:
            try:
                if name == "cloudflare":
                    return _cloudflare(cfg, prompt, aspect, refs, client)
                return _gemini(cfg, prompt, aspect, refs, client)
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
