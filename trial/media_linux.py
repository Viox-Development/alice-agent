import json, subprocess, sys, threading, time
from pathlib import Path
from types import SimpleNamespace
sh=lambda *a: subprocess.run(a,capture_output=True,text=True).stdout.strip()
def now():
    v=sh("pactl","get-sink-volume","@DEFAULT_SINK@").split("/")[1].strip(); m=sh("pactl","get-sink-mute","@DEFAULT_SINK@")
    return v,m,sh("playerctl","status"),sh("playerctl","metadata","xesam:url").split("/")[-1] or sh("playerctl","metadata","title")
from alice.config import load_config
from alice.modes import policy
from alice.tools.base import ToolContext, ToolError
import alice.tools.hands as H, alice.tools.meta as P
def tool(mod,name):
    for v in vars(mod).values():
        if isinstance(v,type) and getattr(v,"name",None)==name: return v()
ctx=ToolContext(cwd=Path.cwd(),config=load_config(),state={"agent":SimpleNamespace(cancel=threading.Event(),interjection=None,session=None)})
policy.set_mode(ctx,"background")
ctx.state["close_looks"]=[]
print("start",now())
for k in ("volumeup","volumeup","volumedown","volumemute","volumemute","playpause","playpause","nexttrack","prevtrack","stop"):
    for name,mod,args in (("hands",H,{"steps":[{"do":"key","keys":k}]}),) if k!="volumedown" else (("reflex",P,{"goal":"lower the volume","keys":[k]}),("reflex",P,{"goal":"volume down"})):
        t=tool(mod,name)
        try: said=t.run(ctx,**args).text
        except Exception as e: said=f"{type(e).__name__}: {e}"
        time.sleep(1); print(f"{name:6} {k:11}",now(),"|",said[:90],flush=True)
