"""generate_image: ALICE makes a picture from a description (alice/imagegen.py) and shows it in the chat."""

from __future__ import annotations

from typing import Any

from alice.tools.base import NETWORK, Tool, ToolContext, ToolError, ToolResult, obj


def _answering_model(ctx: ToolContext) -> str:
    """The model answering this chat ("cliproxy:gpt-6-luna"): its family's picture maker goes first."""
    agent = ctx.state.get("agent")
    if ctx.router is None:
        return ""
    try:
        return str(ctx.router.first_available(getattr(agent, "role", None) or "brain") or "")
    except Exception:  # noqa: BLE001 - an unknown role or broken router: the usual order
        return ""


class GenerateImage(Tool):
    name = "generate_image"
    parallel_safe = True
    description = ("Makes a picture from a description (an illustration, a logo idea, a wallpaper, a photo-like "
                   "scene) and shows it to the user in the chat; it is saved to their Pictures/ALICE folder and "
                   "listed in Create.\n"
                   "- Write the prompt in English, concrete and visual: subject, setting, style, light, colours, "
                   "composition. Text inside the picture comes out unreliably: keep it to a word or two, in quotes.\n"
                   "- One call makes one picture; for variations call it again with a changed prompt.\n"
                   "- `images`: pictures to start from (change, restyle, combine), e.g. one the user sent or one "
                   "you made before; say in the prompt what to change and what to keep.\n"
                   "- Don't make sexual pictures of real people, pictures meant to deceive (a fake document, a fake "
                   "photo of a real event), or pictures of a private person without their consent.")
    parameters = obj({
        "prompt": {"type": "string", "description": "What to draw, in English, as one detailed paragraph."},
        "aspect": {"type": "string", "enum": ["1:1", "16:9", "9:16", "4:3", "3:4", "3:2", "2:3"],
                   "description": "Shape of the picture (default 1:1)."},
        "images": {"type": "array", "items": {"type": "string"},
                   "description": "Paths of pictures to start from (at most 4). Leave out for a new picture."},
    }, ["prompt"])
    risk = NETWORK  # the description goes to the image provider

    def summary(self, args: dict[str, Any]) -> str:
        return str(args.get("prompt") or "")[:80]

    def run(self, ctx: ToolContext, prompt: str, aspect: str = "1:1", images: list[str] | None = None) -> ToolResult:
        from alice import imagegen, work

        if isinstance(images, str):  # some models send the list as JSON text: '["C:/x.png"]'
            import json

            try:
                parsed = json.loads(images) if images.strip().startswith("[") else [images]
            except ValueError:
                parsed = [images]
            images = parsed if isinstance(parsed, list) else [images]
        refs = [ctx.resolve(str(p)) for p in (images or []) if str(p).strip()][:4]
        try:
            pic = imagegen.generate(ctx.config, prompt, aspect or "1:1", refs, model_ref=_answering_model(ctx))
            path = imagegen.save(ctx.config, pic, prompt)
        except imagegen.ImageError as e:
            raise ToolError(str(e)) from e
        except OSError as e:
            raise ToolError(f"could not save the picture: {e}") from e
        from alice.tools.meta import SENT_FILES

        SENT_FILES.add(str(path))
        files = [{"path": str(path), "name": path.name, "size": path.stat().st_size}]
        try:
            work.record_created(files, str(ctx.state.get("session_id") or ""))
        except OSError:
            pass
        preview: list[str] = []
        try:
            from alice.tools.imaging import file_to_png_b64

            preview.append(file_to_png_b64(path, 768))
        except Exception:  # noqa: BLE001 - the card is shown even without a preview
            pass
        note = " (square: this model makes only squares)" if "flux-1" in pic.model and aspect not in ("", "1:1") else ""
        return ToolResult(f"Made and shown to the user: {path}{note}\nProvider: {pic.provider} ({pic.model})",
                          images=preview, files=files)


TOOLS = [GenerateImage()]
