"""SARIF of the trial runs -> one small JSON file a list; run: slim.py <folder of artifacts> <out folder>"""
import json, pathlib, sys
src, out = map(pathlib.Path, sys.argv[1:3]); out.mkdir(parents=True, exist_ok=True)
def loc(l):
    p = l["physicalLocation"]; r = p.get("region", {})
    return [p["artifactLocation"]["uri"], r.get("startLine"), r.get("endLine", r.get("startLine")), r.get("startColumn"), r.get("endColumn")]
for d in sorted(src.iterdir()):
    rows, rules = [], {}
    for f in d.rglob("*.sarif"):
        for run in json.loads(f.read_text())["runs"]:
            tool = run["tool"]
            for part in [tool["driver"], *tool.get("extensions", [])]:
                for r in part.get("rules", []):
                    rules[r["id"]] = {"name": r.get("shortDescription", {}).get("text"), "tags": r.get("properties", {}).get("tags"), "severity": r.get("properties", {}).get("problem.severity")}
            for r in run["results"]:
                flow = [[*loc(x["location"]), x["location"].get("message", {}).get("text")] for x in r["codeFlows"][0]["threadFlows"][0]["locations"]] if r.get("codeFlows") else []
                rows.append({"rule": r["ruleId"], "at": loc(r["locations"][0]), "msg": r["message"]["text"], "flow": flow,
                             "related": [loc(x) for x in r.get("relatedLocations", [])][:4], "suppressed": bool(r.get("suppressions")),
                             "fp": r.get("partialFingerprints", {})})
    rows.sort(key=lambda r: (r["rule"], r["at"][0], r["at"][1] or 0))
    (out / f"{d.name}.json").write_text(json.dumps({"rules": rules, "results": rows}, indent=0))
    print(d.name, len(rows))
