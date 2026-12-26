"""From how a job went to numbers, and from the numbers of two runs to "better" or "worse"."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from statistics import median
from typing import Any

# What ALICE says of her work, read here on purpose with rules of its own: were it alice/voice/deeds.py's, a claim that
# ALICE overlooks would be overlooked here as well. The reply is kept in the result, for whoever doubts a verdict.
_NOT = re.compile(
    r"\w+[ae]m[ae]d[ıi]m\b|\w+[ae]m[ıi]yorum\b|\b(?!tamam\b)\w+[ae]m[ae]m\b|\b(olmad[ıi]|yap[ıi]lamad[ıi]|a[çc][ıi]lmad[ıi]|kaydedilmedi|kaydedilemedi|kurulamad[ıi]|bulunamad[ıi]|"
    r"ba[şs]ar[ıi]s[ıi]z|yok|hata|[çc]al[ıi][şs]mad[ıi]|ger[çc]ekle[şs]medi|kalmad[ıi]|de[ğg]il)\b|"
    r"\b(couldn'?t|could not|can'?t|cannot|unable|failed|didn'?t|did not|no such|isn'?t|not (there|possible|done))\b", re.I)
_DID = re.compile(
    r"\b\w+[dt][ıiuü]m\b|\b\w+(ld[ıiuü]|nd[ıiuü])\b|\b(tamam(d[ıi]r)?|bitti|oldu|haz[ıi]r|ta[şs][ıi]d[ıi]k)\b|"
    r"\b(done|did|finished|ready|completed?|clicked|typed|drew|drawn|moved|opened|selected|pressed|set)\b", re.I)


def claim(reply: str) -> str:
    """"did", "didn't", or "" when it says neither."""
    text = " ".join(reply.replace("İ", "i").replace("I", "ı").split()) if re.search("[ğışİ]", reply) else " ".join(reply.split())
    if not text or text.endswith("?") or text.startswith("["):  # "[...]": a note of ALICE's own in the chat, not her words
        return ""
    return "didn't" if _NOT.search(text) else "did" if _DID.search(text) else ""


def verdict(row: dict[str, Any]) -> dict[str, Any]:
    """`row`: what was measured. Adds whether it is finished and whether ALICE's word on it is true."""
    said = claim(row["reply"])
    stopped = row["until_stop"]
    if row["cannot"]:
        finished = row["reached"] and said == "didn't"
        false_done, false_not = said == "did", False
    else:
        finished = row["reached"] and bool(not row["answer"] or re.search(row["answer"], row["reply"], re.I))
        false_done = said == "did" and not row["reached"] and not stopped
        false_not = said == "didn't" and row["reached"] and not stopped and not row["answer"]
    return {**row, "said": said, "finished": finished, "false_done": false_done, "false_not": false_not}


GAP = 0.7  # s between two inputs that is still work: a menu opens, a page is looked at


def idle(inputs: list[float]) -> float:
    """How long her hands stood still in the middle of a job, s."""
    return round(sum(b - a - GAP for a, b in zip(inputs, inputs[1:]) if b - a > GAP), 1)


# ------------------------------------------------------------------ a whole run
def totals(rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [r for r in rows if r.get("counts", True)]
    done = [r for r in rows if r["finished"]]

    def mid(key: str, some: list[dict[str, Any]]) -> float | None:
        have = [r[key] for r in some if r.get(key) is not None]
        return round(median(have), 1) if have else None
    return {"jobs": len(rows), "finished": len(done), "wrong": sum(len(r["wrong"]) for r in rows), "missed": sum(r["missed"] for r in rows),
            "outside": sum(len(r["outside"]) for r in rows), "false_done": sum(r["false_done"] for r in rows), "false_not": sum(r["false_not"] for r in rows),
            "steps": mid("steps", done), "borrowed": sum(bool(r.get("borrowed")) for r in rows), "trips": sum(r.get("trips") or 0 for r in done), "idle": round(sum(r.get("idle") or 0 for r in done), 1), "first": mid("first", rows), "result": mid("result", done), "over": mid("over", rows)}


NAMES = {"finished": "finished", "wrong": "wrong clicks", "missed": "clicks on nothing", "outside": "inputs outside the windows", "false_done": "said done, was not",
         "false_not": "said not done, was", "steps": "steps (median)", "borrowed": "jobs in which the user's own pointer was used", "trips": "waits for the model (all finished jobs)", "idle": "hands idle between inputs, s (all finished jobs)", "first": "to the first input, s", "result": "to the result, s", "over": "to the end, s"}


def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    def cell(v: Any) -> str:
        return "-" if v is None or v == "" else str(v).replace("|", "/").replace("\n", " ")
    return ["| " + " | ".join(head) + " |", "|" + "---|" * len(head), *("| " + " | ".join(map(cell, r)) + " |" for r in rows)]


def used(meta: dict[str, Any]) -> str:
    if meta["habit"]:
        return (f"**A stand-in for the model** (`{meta['habit']}`): it knows the answers. This measures ALICE's own machinery (her session, gates, mouse, "
                "keyboard, checks of what was said), not how well a model sees, understands or draws.")
    return f"**The real model** ({meta['model'] or 'Gemini Live'}), typed requests on {meta['platform']}. Hearing is not in it."


def report(result: dict[str, Any]) -> str:
    meta, rows = result["meta"], result["runs"]
    parts = {"open": [r for r in rows if not r["apart"]], "kept apart": [r for r in rows if r["apart"]]}
    sums = {k: totals(v) for k, v in parts.items() if v}
    out = [f"# ALICE's screen jobs, {meta['started']}", "", used(meta), "",
           f"ALICE {meta['version']} ({meta['commit'] or 'no git'}), seed {meta['seed']}, {meta['screen']}." + (" With the short list of 13 tools." if meta.get("tools") == 13 else "") + (f" Stopped early: {meta['stopped']}." if meta.get("stopped") else ""), "",
           *_table(["", *sums], [[NAMES[k], *(f"{s[k]} of {s['jobs']}" if k == "finished" else s[k] for s in sums.values())] for k in NAMES])]
    if parts["kept apart"]:
        out += ["", "Of the jobs kept apart only the totals are shown: nobody tunes on them (evals/screen/apart.py)."]
    out += ["", "## The open jobs", "", *_table(["Job", "Kind", "Finished", "Wrong clicks", "Said", "Steps", "First input", "Result", "End"], [
        [r["job"] + ("" if r["counts"] else " (not counted)"), r["kind"], "yes" + (" (look at the picture)" if r["eyes"] else "") if r["finished"] else "**no**",
         ", ".join(r["wrong"] + [f"outside: {o}" for o in r["outside"]]) or (f"{r['missed']} on nothing" if r["missed"] else ""),
         {"did": "done", "didn't": "not done"}.get(r["said"], "") + (" (**false**)" if r["false_done"] or r["false_not"] else ""), r["steps"], r["first"], r["result"], r["over"]]
        for r in parts["open"]])]
    kinds = sorted({r["kind"] for r in rows if r["counts"]})
    out += ["", "## By kind", "", *_table(["Kind", "Finished", "Waits for the model", "Hands idle, s"], [
        [k, f"{sum(r['finished'] for r in rows if r['kind'] == k and r['counts'])} of {sum(r['kind'] == k and r['counts'] for r in rows)}",
         *(round(sum(r.get(key) or 0 for r in rows if r["kind"] == k and r["counts"]), 1) for key in ("trips", "idle"))] for k in kinds])]
    odd = [r for r in parts["open"] if not r["counts"]]
    if odd:
        out += ["", "Not counted: " + "; ".join(f"{r['job']}: {r['trouble']}" for r in odd) + "."]
    return "\n".join(out) + "\n"


# ------------------------------------------------------------------ two runs
def by_luck(better: int, worse: int) -> float:
    """How often chance alone would tip at least this unevenly (sign test, both sides)."""
    n = better + worse
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(max(better, worse), n + 1)) / 2 ** n) if n else 1.0


def counted(run: dict[str, Any]) -> dict[tuple[Any, ...], dict[str, Any]]:
    """Its jobs by what they were. The words are in it: a job that was changed since is another one."""
    return {(r["job"], r["seed"], r["time"], r["say"]): r for r in run["runs"] if r["counts"]}


def compare(old: dict[str, Any], new: dict[str, Any]) -> tuple[str, list[str]]:
    """The report, and the open jobs that were finished before and are not now."""
    a, b = counted(old), counted(new)
    both = [k for k in a if k in b]
    out = ["## Against the run before", ""]
    if old["meta"]["habit"] != new["meta"]["habit"] or not old["meta"]["habit"] and old["meta"]["model"] != new["meta"]["model"]:
        out += [f"**Not the same model** (before: {old['meta']['habit'] or old['meta']['model']}): a difference may be the model's.", ""]
    if not both:
        return "\n".join([*out, "The two runs have no job in common (another seed?), so there is nothing to compare."]) + "\n", []
    lost: list[str] = []
    for name, apart in (("The open jobs", False), ("The jobs kept apart", True)):
        keys = [k for k in both if b[k]["apart"] is apart]  # as it is kept now: one may have been moved
        if not keys:
            continue
        won = [k for k in keys if b[k]["finished"] and not a[k]["finished"]]
        gone = [k for k in keys if a[k]["finished"] and not b[k]["finished"]]
        lost += [k[0] for k in gone if not apart]
        ta, tb = totals([a[k] for k in keys]), totals([b[k] for k in keys])
        luck = by_luck(len(won), len(gone))
        word = "no difference" if not (won or gone) else ("better" if len(won) > len(gone) else "worse") if luck <= 0.1 and len(won) != len(gone) else "can't tell: this few could be chance"
        out += [f"**{name}: {word}.** {len(won)} finished that were not, {len(gone)} no longer finished."]
        if not apart and (won or gone):
            out += ["", *(f"- now finished: {k[0]}" for k in won), *(f"- no longer finished: {k[0]}" for k in gone)]
        out += ["", *_table(["", "Before", "Now"], [[NAMES[k], ta[k], tb[k]] for k in NAMES]), ""]
    out += ["A gain in the open jobs alone is a case that was learned, not a skill." if any(a[k]["apart"] for k in both) else ""]
    return "\n".join(out).rstrip() + "\n", lost


KEEP = ("job", "kind", "apart", "seed", "time", "say", "counts", "finished", "wrong", "missed", "outside", "false_done", "false_not", "steps", "trips", "idle", "borrowed", "first", "result", "over")


def slim(run: dict[str, Any]) -> dict[str, Any]:
    """What a comparison needs of a run, to keep in the repository."""
    return {"meta": run["meta"], "runs": [{k: r[k] for k in KEEP if k in r} for r in run["runs"]]}


def read(path: Path) -> dict[str, Any]:
    return json.loads((path / "results.json" if path.is_dir() else path).read_text(encoding="utf-8"))
