import sys, os, subprocess, json, threading, time, x
from Xlib import X, XK, display
from Xlib.ext import xtest
wm, kind, mode = sys.argv[1:4]; userkind = sys.argv[4] if len(sys.argv)>4 else "tk"
num = 100+os.getpid()%800; os.environ["DISPLAY"]=f":{num}"
ps=[subprocess.Popen(["Xvfb",f":{num}","-screen","0","1280x900x24","-noreset"],stderr=subprocess.DEVNULL)]; time.sleep(1)
subprocess.run(["setxkbmap","tr"],stderr=subprocess.DEVNULL)
cmd={"openbox":["openbox"],"xfwm4":["xfwm4","--compositor=off"],"metacity":["metacity","--no-composite"],"kwin":["kwin_x11"],"mutter":["mutter","--x11"]}[wm]
ps.append(subprocess.Popen(["dbus-run-session"]+cmd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)); time.sleep(3)
class App:
    def __init__(s,kind,role,xx,y):
        s.ev=[]; s.p=subprocess.Popen([sys.executable,"appweb.py",kind,role,str(xx),str(y)] if kind in ("electron","chrome","firefox") else ["/usr/bin/python3.12","app.py",kind,role,str(xx),str(y)],stdout=subprocess.PIPE,stderr=open("err_"+role,"w"),text=True); ps.append(s.p)
        threading.Thread(target=lambda:[s.ev.append(json.loads(l)) for l in s.p.stdout if l[0]=="{"],daemon=True).start()
        for _ in range(400):
            time.sleep(.1)
            if s.of("ready"): break
        s.r=s.of("ready")[0]
    def of(s,*n): return [e for e in s.ev if e["e"] in n]
    def new(s,f):
        a=len(s.ev); f(); time.sleep(.35); return s.ev[a:]
t=App(kind,"target",640,120); u=App(userkind,"user",800 if wm=="mutter" and t.r["x"]<300 else 60,120); time.sleep(.5)
d=x.open_(); root=d.screen().root; NA=d.intern_atom("_NET_ACTIVE_WINDOW")
active=lambda:(lambda p:p.value[0] if p else 0)(root.get_full_property(NA,0))
ud=x.open_(); uroot=ud.screen().root
def uclick(xx,y):
    xtest.fake_input(ud,X.MotionNotify,x=xx,y=y); ud.sync(); time.sleep(.05)
    for e in (X.ButtonPress,X.ButtonRelease): xtest.fake_input(ud,e,1); ud.sync(); time.sleep(.03)
def uwheel(xx,y):
    xtest.fake_input(ud,X.MotionNotify,x=xx,y=y); ud.sync(); time.sleep(.2)
    for _ in range(3):
        for e in (X.ButtonPress,X.ButtonRelease): xtest.fake_input(ud,e,5); ud.sync(); time.sleep(.05)
print("the user's wheel",[(e["e"]) for e in t.new(lambda:uwheel(t.r["x"]+100,t.r["y"]+200))])
uclick(t.r["x"]+190,t.r["y"]+30); print("the user's wheel after a click",[(e["e"]) for e in t.new(lambda:uwheel(t.r["x"]+100,t.r["y"]+200))])
uclick(u.r["x"]+100,u.r["y"]+80); time.sleep(.5); front=active()
if mode=="base":
    ev=t.new(lambda:(uclick(t.r["x"]+190,t.r["y"]+30))); print("base",wm,kind,ev); ev=t.new(lambda:(uclick(t.r["x"]+190,t.r["y"]+30))); print("again",ev)
    for q in reversed(ps): q.kill()
    os._exit(0)
print("NO PAIR: user's wheel over the window behind",[e["e"] for e in t.new(lambda:uwheel(t.r["x"]+100,t.r["y"]+200))])
if os.environ.get("PAIR"):
    p_,k_=x.add(d,"PLAIN"); time.sleep(.5)
    print("PLAIN PAIR: user's wheel",[e["e"] for e in t.new(lambda:uwheel(t.r["x"]+100,t.r["y"]+200))])
    uwheel(u.r["x"]+100,u.r["y"]+80)
    x.client_pointer(d,0,p_); xtest.fake_input(d,X.MotionNotify,x=t.r["x"]+110,y=t.r["y"]+210); d.sync(); time.sleep(.3)
    def pw():
        for _ in range(3): xtest.fake_input(d,X.ButtonPress,5); xtest.fake_input(d,X.ButtonRelease,5); d.sync(); time.sleep(.1)
    print("PLAIN PAIR: its wheel",[e["e"] for e in t.new(pw)])
    xtest.fake_input(d,X.MotionNotify,x=3,y=3); d.sync(); time.sleep(.3); x.client_pointer(d,0,2); x.remove(d,p_); time.sleep(.5)
    print("PAIR GONE: user's wheel",[e["e"] for e in t.new(lambda:uwheel(t.r["x"]+100,t.r["y"]+200))],"alive",t.p.poll() is None)
    uwheel(u.r["x"]+100,u.r["y"]+80); [q.kill() for q in reversed(ps)]; os._exit(0)
uwheel(u.r["x"]+100,u.r["y"]+80)
# user simulation
stop=False; pause=False; typed=[]; moved=[0,0]; jumps=[]
codes={c:ud.keysym_to_keycode(XK.string_to_keysym(c)) for c in "abcdefg"}
def user():
    n=0
    while not stop:
        if pause: time.sleep(.01); continue
        q=uroot.query_pointer()
        if moved[0] and (q.root_x,q.root_y)!=tuple(moved): jumps.append((q.root_x,q.root_y))
        if "q" not in mode or n==0: moved[:]=[u.r["x"]+50+n%200,u.r["y"]+70+n%20]; xtest.fake_input(ud,X.MotionNotify,x=moved[0],y=moved[1]); ud.sync()
        if n%3==0:
            c="abcdefg"[(n//3)%7]; typed.append(c)
            xtest.fake_input(ud,X.KeyPress,codes[c]); xtest.fake_input(ud,X.KeyRelease,codes[c]); ud.sync()
        n+=1; time.sleep(.01)

sys.path.insert(0,"'+os.getcwd()+'/.."); import logging; logging.disable(50)
from alice.modes.own.x11 import XHand; from alice.modes.own.x11_api import X11; from alice.modes.own.pointer import OwnPointer; from alice.modes.own import NotOwn
hand=XHand(X11(),show=lambda *a:None); hand.begin()
if os.environ.get("TRACE"):
    A=hand.api
    def w(n):
        f=getattr(A,n)
        def g(*z,**k):
            A.lock.acquire(); r=f(*z,**k); print(round(time.time()%100,3),n,z,r,"focus",A.u.get_input_focus().focus,"active",A.active(),"worked",hand._worked); A.lock.release(); return r
        setattr(A,n,g)
    for n in ("tell_escape","bring_back","users_caught"): w(n)
import types; pg=OwnPointer(hand,types.SimpleNamespace(position=lambda:(0,0),scroll=None,hscroll=None)); TT={}
def timed(n,f): t0=time.time(); f(); TT[n]=round(time.time()-t0,2)
th=threading.Thread(target=user); th.start(); res={}; tx,ty=t.r["x"],t.r["y"]
def chk(name,f,good):
    if name not in os.environ.get('ONLY',name).split(','): return
    a0=active(); fo=len(u.of("focusout")); err=[]
    def g():
        t0=time.time()
        try: f()
        except Exception as e: err.append(f"{type(e).__name__}: {str(e)[:150]}")
        TT[name]=round(time.time()-t0,2)
    ev=t.new(g); ok=good(ev); lost=len(u.of("focusout"))-fo
    res[name]=f"{TT[name]}s "+("ok" if ok else "NO "+json.dumps(ev[-3:]))+(f" USERFOCUSLOST{lost}" if lost else "")+("" if active()==front else " ACTIVE-CHANGED")+(" "+err[0] if err else "")
has=lambda n,c=1:(lambda ev:len([e for e in ev if e["e"]==n])>=c)
try:

    A=hand.api
    def bare():
        A.ensure(); A.move(tx+110,ty+210); time.sleep(.3)
        for _ in range(3): A.h.xtest_fake_input(4,5); A.h.sync(); time.sleep(.05); A.h.xtest_fake_input(5,5); A.h.sync(); time.sleep(.05)
    def w(name,dx=0):
        A.move(tx+110+dx,ty+210); time.sleep(.3)
        def go():
            for _ in range(3): A.h.xtest_fake_input(4,5); A.h.sync(); time.sleep(.05); A.h.xtest_fake_input(5,5); A.h.sync(); time.sleep(.05)
        got=[e["e"] for e in t.new(go)]; print("STEPS %-34s"%name,"ok" if got.count("wheel")>=3 else "NO",got,flush=True)
    A.ensure(); cl=t.r["xid"]; top=None
    A.move(tx+110,ty+210); time.sleep(.2); pl=A.under(); cl=pl.client
    w("bare")
    A.focus(cl,True); time.sleep(.3); w("told of the focus"); w("  1 px on",1)
    A.focus(cl,False); time.sleep(.3); w("told it is gone"); w("  1 px on",1)
    A.move(tx+110,ty+210); A.press(1,A.under().deepest); time.sleep(.05); A.release(1); time.sleep(.3); w("pressed without the focus"); w("  1 px on",1)
    A.move(3,3); time.sleep(.3); w("left the window and back")
    A.focus(cl,True); A.move(tx+110,ty+210); A.press(1,A.under().deepest); time.sleep(.05); A.release(1); time.sleep(.3); w("pressed with the focus"); w("  1 px on",1)
    A.focus(cl,False); time.sleep(.3); w("focus gone after it")
    A.move(3,3); time.sleep(.3); w("left the window and back")
    time.sleep(2); w("2 s later")
    pg.click(tx+110,ty+210); time.sleep(.3); w("her own click")
    pg.click(tx+190,ty+30); time.sleep(.3); w("her own click on the field"); w("  1 px on",1)
    A.move(3,3); time.sleep(.3); w("left the window and back")
    A.focus(cl,False); time.sleep(.3); w("focus gone")
    pg.click(tx+110,ty+210); time.sleep(.3); w("clicked beside the field")
    print("STEPS the user's wheel",[e["e"] for e in t.new(lambda:uwheel(tx+100,ty+200))],flush=True)
    hand.leave() if hasattr(hand,"leave") else A.drop(); time.sleep(.5)
    print("STEPS the user's after the pair went",[e["e"] for e in t.new(lambda:uwheel(tx+100,ty+200))],flush=True)
    [q.kill() for q in reversed(ps)]; os._exit(0)
    chk("click",lambda:pg.click(tx+190,ty+30),has("click"))
    chk("double",lambda:pg.click(tx+100,ty+200,clicks=2,interval=.06),has("double")); time.sleep(.5)
    chk("wheel",lambda:pg.scroll(-3,tx+100,ty+200),has("wheel",3))
    A=hand.api
    def plain(n=3,gap=.05):
        for _ in range(n): A.h.xtest_fake_input(4,5); A.h.sync(); time.sleep(gap); A.h.xtest_fake_input(5,5); A.h.sync(); time.sleep(gap)
    def at(): hand._go(tx+110,ty+210); hand._moved(tx+110,ty+210,show=False); time.sleep(.05)
    for nm,button in (("first",None),("after telling focus off",0),("after focus on",1),("after a click",2),("focus off again",0)):
        def f(b=button):
            pl=hand._go(tx+110,ty+210)
            if b==0: A.focus(pl.client,False)
            if b==1: A.focus(pl.client,True)
            if b==2: pg.click(tx+190,ty+30); at()
            if b==0: hand.api.move(tx+112,ty+212)
            time.sleep(.3); plain()
        chk("wheel "+nm,f,has("wheel",3)); print(nm,res.get("wheel "+nm),flush=True)
    print("ready",t.r,"front",front,"user",u.r); print("her devices",[tuple(e)[:5] for e in x.devices(d)])
    chk("tab strip",lambda:pg.click(tx+300,ty-75),lambda ev:True)
    def stroke():
        pg.mouseDown(tx+50,ty+150)
        for i in range(60): pg.dragTo(tx+50+i*3,ty+150+i*2,mouseDownUp=False); time.sleep(.008)
        pg.mouseUp()
    def goodstroke(ev):
        pts=[(e["x"],e["y"]) for e in ev if e["e"] in("down","drag","up")]
        ox,oy=OFF=(pts[0][0]-50,pts[0][1]-50) if pts else (0,0)
        bad=[q for q in pts if not(-5<=q[0]-ox-50<=185) or abs((q[1]-oy-50)-(q[0]-ox-50)*2/3)>3]
        res["strokepts"]=f"{len(pts)} pts {len(bad)} off"; return len(pts)>20 and not bad
    chk("stroke",stroke,goodstroke)
    if not os.environ.get("NOMENU"): chk("menu open",lambda:pg.click(tx+100,ty+250,button="right"),has("right")); time.sleep(.4)
    if not os.environ.get("NOMENU"): chk("menu item",lambda:pg.click(tx+100+int(40),ty+250+int(14)),has("menuitem"))
    if os.environ.get("TRACE"):
        for _ in range(0): print(round(time.time()%100,2),"active",active(),"caught",hand.api.users_caught(),"focus",uroot.display and ud.get_input_focus().focus); time.sleep(.05)
    chk("dialog",lambda:pg.click(tx+100,ty+250,button="middle"),has("dialog")); time.sleep(.6); res["dialog"]=res.get("dialog","")+" then "+("front is the user's" if active()==front else "FRONT IS NOT")
    chk("entryclick",lambda:pg.click(tx+100,ty+80),lambda ev:True)
    def last(): tt=t.of("text"); return tt[-1]["t"] if tt else None
    T=os.environ.get("TEXT") or "Yalnız ışığı ÖĞRENDİ: 1+1=2? @%&/ привет €ñ 😀 łódź!"
    chk("type",lambda:hand.text(T),lambda ev:True); time.sleep(.3); res["type"]=res.get("type","");  res["type"]=("same " if last()==T else "NO ")+res["type"]+" "+repr(last())
    chk("ctrl+k",lambda:hand.keys(["ctrl","k"],[1,1]),has("ctrl+k")); chk("ctrl+shift+k",lambda:hand.keys(["ctrl","shift","k"],[1]*3),has("ctrl+shift+k"))
    chk("backspace",lambda:hand.keys(["backspace"],[1]),lambda ev:last()==T[:-1])
    chk("alt+f4",lambda:hand.keys(["alt","f4"],[1,1]),lambda ev:not ev)
    chk("title bar",lambda:pg.click(tx+100,ty-8),lambda ev:not ev)
finally:
    hand.end()
    if "x" in mode: os.environ["CRASH"]="1"
    t0=time.time(); 
    if "x" in mode: 
        # a crash: the connections close, nothing is given back; the user goes on in that app, then ALICE starts anew
        hand._timer.cancel(); hand.api.h.close(); hand.api.u.close(); time.sleep(.3)
        pause=True; time.sleep(.1); moved[0]=0
        ev=t.new(lambda:(uclick(tx+190,ty+30),uclick(u.r["x"]+100,u.r["y"]+80))); pause=False; res["user in app before the next start"]=has("click")(ev)
        import re, alice.modes.own.x11_api as xa
        a=X11(); a.name="ALICE 1.1"; xa.NAME=re.compile(r"^ALICE (\d+)\.(\d+) pointer$"); import psutil; real=psutil.Process
        class P:
            def __init__(s,*q): raise psutil.NoSuchProcess(1)
        psutil.Process=P; res["cleaned"]=a.clean(); psutil.Process=real
    else: hand.leave()
    res["left in"]=round(time.time()-t0,2); res["pair gone"]=not any("ALICE" in e[3] for e in x.devices(d)); res["apps alive"]=t.p.poll() is None and u.p.poll() is None
    stop=True; th.join(); time.sleep(.5)
    ut=(u.of("text") or [{"t":""}])[-1]["t"]; res["user"]=f"typed {len(typed)} got {len(ut)} same={ut==''.join(typed)} jumps={len(jumps)} focusouts={len(u.of('focusout'))}"
    def later():
        uclick(tx+190,ty+30); uclick(tx+100,ty+80)
        for c in "gfe": xtest.fake_input(ud,X.KeyPress,codes[c]); xtest.fake_input(ud,X.KeyRelease,codes[c]); ud.sync(); time.sleep(.03)
    print("AFTER ALICE: user's wheel",[e["e"] for e in t.new(lambda:uwheel(tx+100,ty+200))])
    ev=t.new(later); print(ev)
    if not has('click')(ev):
        print('waited',t.new(lambda:time.sleep(2)))
        pr=root.create_window(0,0,1,1,0,0,window_class=X.InputOnly)
        for dd,nm in ((ud,"user"),): print("probe",pr.grab_pointer(False,0,1,1,0,0,0), "active",active(),"target",t.r["xid"],"front",front, "qp",uroot.query_pointer())
        print("again",t.new(lambda:uclick(tx+190,ty+30)),active()); print("third",t.new(lambda:uclick(tx+190,ty+30)))
    res["user in app after"]=has("click")(ev) and (([e for e in ev if e["e"]=="text"] or [{"t":""}])[-1]["t"])
    print("==",wm,kind,mode,"user:"+userkind); [print("  ",a,b) for a,b in res.items()]
    for q in reversed(ps): q.kill()
