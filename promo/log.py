"""Like scripts/ui_shots_log.py, for videos too."""
import base64, sys
from pathlib import Path
for f in sorted(Path(sys.argv[1]).glob("*")):
    if f.suffix not in (".jpg", ".png", ".mp4", ".txt"):
        continue
    d = base64.b64encode(f.read_bytes()).decode()
    p = [d[i:i + 48000] for i in range(0, len(d), 48000)] or [""]
    for n, c in enumerate(p, 1):
        print(f"SHOT {f.name} {n}/{len(p)} {c}", flush=True)
