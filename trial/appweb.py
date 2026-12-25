"""The same window as app.py, as a page in a browser: python appweb.py chrome|firefox|electron ROLE X Y"""
import sys,json,threading,subprocess,tempfile,os,shutil,time
from http.server import ThreadingHTTPServer,BaseHTTPRequestHandler
from pathlib import Path
kind,role,x,y=sys.argv[1],sys.argv[2],int(sys.argv[3]),int(sys.argv[4]); L=threading.Lock()
def log(**k):
    with L: print(json.dumps(k),flush=True)
PAGE="""<!doctype html><meta charset=utf-8><title>%s</title><style>body{margin:0;overflow:hidden}*{box-sizing:border-box}#b,#i,#c{position:absolute;left:0;width:380px}</style>
<button id=b style="top:0;height:60px">B</button><input id=i style="top:60px;height:40px"><canvas id=c width=380 height=300 style="top:100px;background:#eef"></canvas><script>
let q=Promise.resolve();const t=o=>{q=q.then(()=>fetch('/ev',{method:'POST',body:JSON.stringify(o)}).catch(()=>0))};
b.onclick=()=>t({e:'click'});i.oninput=()=>t({e:'text',t:i.value});
const p=e=>({x:e.offsetX,y:e.offsetY});c.onmousedown=e=>{if(e.button==0)t({e:'down',...p(e)});if(e.button==2)t({e:'right'});if(e.button==1)t({e:'middle'})};c.onmousemove=e=>{if(e.buttons&1)t({e:'drag',...p(e)})};c.onmouseup=e=>{if(e.button==0)t({e:'up',...p(e)})};
c.ondblclick=()=>t({e:'double'});c.addEventListener('wheel',e=>t({e:'wheel',d:e.deltaY}));
addEventListener('keydown',e=>{if(e.ctrlKey&&e.code=='KeyK'){t({e:e.shiftKey?'ctrl+shift+k':'ctrl+k'});e.preventDefault()}});
addEventListener('focus',()=>t({e:'focusin'}));addEventListener('blur',()=>t({e:'focusout'}));
addEventListener('mousemove',e=>t({e:'origin',x:e.screenX-e.clientX,y:e.screenY-e.clientY}));addEventListener('wheel',e=>t({e:'anywheel',m:e.deltaMode,d:e.deltaY}),{passive:true,capture:true});</script>"""%role
class H(BaseHTTPRequestHandler):
    def do_GET(s): b=PAGE.encode(); s.send_response(200); s.send_header("Content-Type","text/html; charset=utf-8"); s.end_headers(); s.wfile.write(b)
    def do_POST(s):
        o=json.loads(s.rfile.read(int(s.headers["Content-Length"]))); s.send_response(204); s.end_headers()
        if o["e"]=="origin": got.append(o)
        else: log(**o)
    def log_message(s,*a): pass
got=[]; h=ThreadingHTTPServer(("127.0.0.1",0),H); threading.Thread(target=h.serve_forever,daemon=True).start(); url=f"http://127.0.0.1:{h.server_port}/"
T=Path(tempfile.mkdtemp()); (T/"p").mkdir()
if kind=="electron":
    (T/"package.json").write_text('{"name":"t","main":"m.js"}')
    (T/"m.js").write_text("const {app,BrowserWindow}=require('electron');app.whenReady().then(()=>{const w=new BrowserWindow({x:%d,y:%d,width:420,height:460,autoHideMenuBar:true});w.loadURL('%s')})"%(x,y,url))
    cmd=[os.environ.get("ELECTRON","/home/claude/el/node_modules/electron/dist/electron"),"--no-sandbox","--ozone-platform=x11",str(T)]
elif kind=="chrome": cmd=[shutil.which("google-chrome") or "chromium","--no-first-run","--no-default-browser-check","--ozone-platform=x11","--no-sandbox","--password-store=basic",f"--user-data-dir={T/'p'}",f"--window-position={x},{y}","--window-size=620,600",url]
else:
    (T/"p/user.js").write_text("".join(f'user_pref("{k}", {v});\n' for k,v in {"browser.aboutwelcome.enabled":"false","browser.shell.checkDefaultBrowser":"false","datareporting.policy.dataSubmissionEnabled":"false","browser.startup.homepage_override.mstone":'"ignore"',"termsofuse.bypassNotification":"true","trailhead.firstrun.didSeeAboutWelcome":"true"}.items()))
    cmd=["firefox","--no-remote","--profile",str(T/"p"),"--width","620","--height","600",url]
os.environ["MOZ_ENABLE_WAYLAND"]="0"
pr=subprocess.Popen(cmd,stdout=subprocess.DEVNULL,stderr=open("err_browser","w"))
from Xlib import display,X
from Xlib.ext import xtest
d=display.Display(); root=d.screen().root
def find(w,depth=0):
    try:
        n=w.get_full_property(d.intern_atom("_NET_WM_NAME"),0) or w.get_full_property(d.intern_atom("WM_NAME"),0)
        if n and role in (n.value.decode() if isinstance(n.value,bytes) else str(n.value)) and w.get_attributes().map_state==2: return w
        for c in w.query_tree().children:
            r=find(c,depth+1)
            if r: return r
    except Exception: return None
for _ in range(200):
    time.sleep(.2); w=find(root)
    if w: break
else: log(e="none"); sys.exit("no window")
if kind=="firefox": w.configure(x=x,y=y); d.sync()
time.sleep(2.5); p=root.translate_coords(w,0,0); g=w.get_geometry(); ox,oy=-p.x if p.x<=0 else p.x,-p.y if p.y<=0 else p.y
q=w.translate_coords(root,0,0); ox,oy=abs(p.x),abs(p.y)
got.clear()
for n in range(40):
    if len(got)>3: break
    xtest.fake_input(d,X.MotionNotify,x=ox+60+n,y=oy+g.height-120+n%5); d.sync(); time.sleep(.1)
if role=="user": 
    pass
log(e="ready",x=int(got[-1]["x"]),y=int(got[-1]["y"]),xid=w.id,win=[ox,oy,g.width,g.height]) if got else log(e="noorigin",at=[ox,oy,g.width,g.height])
pr.wait()
