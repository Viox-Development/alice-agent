"""Reads what is really published (GitHub releases, Hugging Face models) into data/*.json for build.py.

    python fetch.py            all of it
    python fetch.py releases   only the releases

Any failure ends with an error, so a build without fresh facts never replaces the live site.
"""

from __future__ import annotations

import json
import os
import sys
import tomllib
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CFG = tomllib.loads((HERE / "site.toml").read_text("utf-8"))


def get(url: str, headers: dict[str, str] | None = None) -> object:
    req = urllib.request.Request(url, headers={"User-Agent": "site-build", **(headers or {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def releases() -> list[dict]:
    token = os.environ.get("GITHUB_TOKEN", "")
    head = {"Accept": "application/vnd.github+json", **({"Authorization": f"Bearer {token}"} if token else {})}
    rows = get(f"https://api.github.com/repos/{CFG['repo']}/releases?per_page=100", head)
    out = [{"tag": r["tag_name"], "date": r["published_at"][:10], "url": r["html_url"], "body": r["body"] or "",
            "files": [{"name": a["name"], "size": a["size"], "sha256": (a.get("digest") or "").removeprefix("sha256:"),
                       "url": a["browser_download_url"]} for a in r["assets"]]}
           for r in rows if not r["draft"] and not r["prerelease"]]
    if not out:
        raise SystemExit("no published release found")
    return sorted(out, key=lambda r: r["date"], reverse=True)


def model(info: dict) -> dict:
    """The facts of one model page, from the model's own card. What the card leaves out stays empty."""
    card = info.get("cardData") or {}
    base = card.get("base_model") or []
    lang = card.get("language") or []
    tests = [{"task": (r.get("task") or {}).get("name") or (r.get("task") or {}).get("type") or "",
              "data": (r.get("dataset") or {}).get("name") or "", "metric": m.get("name") or m.get("type") or "",
              "value": m.get("value")}
             for entry in info.get("model-index") or card.get("model-index") or []
             for r in entry.get("results") or [] for m in r.get("metrics") or []]
    gguf = info.get("gguf") or {}
    params = (info.get("safetensors") or {}).get("total") or gguf.get("total")
    return {"id": info["id"], "name": info["id"].split("/")[1], "url": f"https://huggingface.co/{info['id']}",
            "updated": (info.get("lastModified") or "")[:10], "created": (info.get("createdAt") or "")[:10],
            "license": card.get("license_name") or card.get("license") or "", "gated": bool(info.get("gated")),
            "base": [base] if isinstance(base, str) else base, "languages": [lang] if isinstance(lang, str) else lang,
            "task": info.get("pipeline_tag") or "", "params": params, "context": gguf.get("context_length"),
            "tests": tests, "datasets": card.get("datasets") or [],
            "files": [{"name": s["rfilename"], "size": s.get("size") or 0} for s in info.get("siblings") or []
                      if s["rfilename"].endswith((".gguf", ".safetensors", ".bin", ".onnx"))]}


def models() -> list[dict]:
    who = urllib.parse.quote(CFG["hf_author"])
    rows = get(f"https://huggingface.co/api/models?author={who}&limit=100")
    out = [model(get(f"https://huggingface.co/api/models/{urllib.parse.quote(r['id'])}?blobs=true"))
           for r in rows if not r.get("private")]
    return sorted(out, key=lambda m: m["created"], reverse=True)


if __name__ == "__main__":
    want = sys.argv[1:] or ["releases", "models"]
    (HERE / "data").mkdir(exist_ok=True)
    for name, read in (("releases", releases), ("models", models)):
        if name in want:
            rows = read()
            (HERE / "data" / f"{name}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", "utf-8")
            print(f"{name}: {len(rows)}")
