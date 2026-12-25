import sys, json, threading
kind, role, x, y = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
def log(**k): print(json.dumps(k), flush=True)
W,H=380,420
def tk():
    import tkinter as T
    r=T.Tk(); r.title(role); r.geometry(f"{W}x{H}+{x}+{y}")
    b=T.Button(r,text="B",command=lambda:log(e="click")); b.place(x=0,y=0,width=W,height=60)
    e=T.Entry(r); e.place(x=0,y=60,width=W,height=40)
    c=T.Canvas(r,bg="white"); c.place(x=0,y=100,width=W,height=300)
    e.bind("<KeyRelease>",lambda _:log(e="text",t=e.get()))
    e.bind("<Control-k>",lambda _:log(e="ctrl+k")); e.bind("<Control-Shift-K>",lambda _:log(e="ctrl+shift+k"))
    c.bind("<Double-Button-1>",lambda _:log(e="double"))
    m=T.Menu(r,tearoff=0); m.add_command(label="Item one long",command=lambda:log(e="menuitem"))
    c.bind("<Button-3>",lambda v:(log(e="right"),m.tk_popup(v.x_root,v.y_root)))
    def dlg(_):
        w=T.Toplevel(r); w.geometry("200x100+700+600"); T.Entry(w).pack(); log(e="dialog")
    c.bind("<Button-2>",dlg)
    c.bind("<Button-4>",lambda _:log(e="wheel",d=1)); c.bind("<Button-5>",lambda _:log(e="wheel",d=-1))
    c.bind("<Button-1>",lambda v:log(e="down",x=v.x,y=v.y)); c.bind("<B1-Motion>",lambda v:log(e="drag",x=v.x,y=v.y)); c.bind("<ButtonRelease-1>",lambda v:log(e="up",x=v.x,y=v.y))
    r.bind("<FocusIn>",lambda v:log(e="focusin") if v.widget is r else None); r.bind("<FocusOut>",lambda v:log(e="focusout") if v.widget is r else None)
    if role=="user": e.focus_force()
    r.after(700,lambda:log(e="ready",x=r.winfo_rootx(),y=r.winfo_rooty(),xid=r.winfo_id()))
    r.mainloop()
def gtk3():
    import gi; gi.require_version("Gtk","3.0"); from gi.repository import Gtk,Gdk,GLib
    w=Gtk.Window(title=role); w.set_default_size(W,H); w.set_decorated(True)
    f=Gtk.Fixed(); w.add(f)
    b=Gtk.Button(label="B"); b.set_size_request(W,60); b.connect("clicked",lambda *_:log(e="click")); f.put(b,0,0)
    e=Gtk.Entry(); e.set_size_request(W,40); f.put(e,0,60); e.connect("changed",lambda *_:log(e="text",t=e.get_text()))
    c=Gtk.DrawingArea(); c.set_size_request(W,300); f.put(c,0,100)
    c.add_events(Gdk.EventMask.BUTTON_PRESS_MASK|Gdk.EventMask.BUTTON_RELEASE_MASK|Gdk.EventMask.BUTTON_MOTION_MASK|Gdk.EventMask.SCROLL_MASK)
    m=Gtk.Menu(); i=Gtk.MenuItem(label="Item one long"); i.connect("activate",lambda *_:log(e="menuitem")); m.append(i); m.show_all()
    def press(_,v):
        if v.type==Gdk.EventType._2BUTTON_PRESS: log(e="double")
        elif v.type==Gdk.EventType.BUTTON_PRESS and v.button==3: log(e="right"); m.popup_at_pointer(v)
        elif v.type==Gdk.EventType.BUTTON_PRESS and v.button==1: log(e="down",x=v.x,y=v.y)
        elif v.type==Gdk.EventType.BUTTON_PRESS and v.button==2: d2=Gtk.Window(title="dialog"); d2.set_default_size(200,100); d2.add(Gtk.Entry()); d2.show_all(); log(e="dialog")
    c.connect("button-press-event",press); c.connect("motion-notify-event",lambda _,v:log(e="drag",x=v.x,y=v.y)); c.connect("button-release-event",lambda _,v:log(e="up",x=v.x,y=v.y) if v.button==1 else None)
    c.connect("scroll-event",lambda _,v:log(e="wheel",d=1 if v.direction==0 else -1))
    def key(_,v):
        if v.keyval in (107,75) and v.state&4: log(e="ctrl+shift+k" if v.state&1 else "ctrl+k"); return True
    w.connect("key-press-event",key); w.connect("focus-in-event",lambda *_:log(e="focusin")); w.connect("focus-out-event",lambda *_:log(e="focusout"))
    w.show_all(); w.move(x,y); (e if role=="user" else b).grab_focus()
    def rdy():
        _,ox,oy=w.get_window().get_origin(); log(e="ready",x=ox,y=oy,xid=w.get_window().get_xid())
    GLib.timeout_add(700,rdy); Gtk.main()
def gtk4():
    import os; os.environ["GDK_BACKEND"]="x11"; os.environ["GSK_RENDERER"]="cairo"
    import gi; gi.require_version("Gtk","4.0"); from gi.repository import Gtk,Gdk,GLib
    gi.require_version("GdkX11","4.0"); from gi.repository import GdkX11
    Gtk.init(); w=Gtk.Window(title=role); w.set_default_size(W,H); f=Gtk.Fixed(); w.set_child(f); w.set_titlebar(None)
    b=Gtk.Button(label="B"); b.set_size_request(W,60); b.connect("clicked",lambda *_:log(e="click")); f.put(b,0,0)
    e=Gtk.Entry(); e.set_size_request(W,40); f.put(e,0,60); e.connect("changed",lambda *_:log(e="text",t=e.get_text()))
    c=Gtk.DrawingArea(); c.set_size_request(W,300); f.put(c,0,100)
    pop=Gtk.Popover(); pb=Gtk.Button(label="Item one long"); pop.set_child(pb); pop.set_parent(c); pb.connect("clicked",lambda *_:log(e="menuitem"))
    g=Gtk.GestureClick(); g.set_button(0)
    def pr(g_,n,px,py):
        bt=g.get_current_button()
        if bt==3:
            log(e="right"); r=Gdk.Rectangle(); r.x,r.y,r.width,r.height=int(px),int(py),1,1; pop.set_pointing_to(r); pop.popup()
        elif n==2: log(e="double")
        else: log(e="down",x=px,y=py)
    g.connect("pressed",pr); c.add_controller(g)
    d=Gtk.GestureDrag(); st=[0,0]
    d.connect("drag-begin",lambda _,a,bb:st.__setitem__(slice(None),[a,bb])); d.connect("drag-update",lambda _,a,bb:log(e="drag",x=st[0]+a,y=st[1]+bb)); d.connect("drag-end",lambda _,a,bb:log(e="up",x=st[0]+a,y=st[1]+bb)); c.add_controller(d)
    s=Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL); s.connect("scroll",lambda _,a,bb:(log(e="wheel",d=-bb),True)[1]); c.add_controller(s)
    k=Gtk.EventControllerKey(); k.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
    def key(_,v,code,state):
        if v in (107,75) and state&4: log(e="ctrl+shift+k" if state&1 else "ctrl+k"); return True
        return False
    k.connect("key-pressed",key); w.add_controller(k)
    w.connect("notify::is-active",lambda *_:log(e="focusin" if w.is_active() else "focusout"))
    w.present(); (e if role=="user" else b).grab_focus()
    def rdy():
        from Xlib import display; dd=display.Display(); xid=w.get_surface().get_xid(); win=dd.create_resource_object("window",xid)
        fr=win
        while True:
            p=fr.query_tree().parent
            if p.id==dd.screen().root.id: break
            fr=p

        win.configure(x=x,y=y); dd.sync()
        def r2():
            t=win.translate_coords(dd.screen().root,0,0); 
            bx,by=b.translate_coordinates(w,0,0); tr=w.get_surface_transform()
            log(e="ready",x=-t.x+int(tr[0]+bx),y=-t.y+int(tr[1]+by),xid=xid)
        GLib.timeout_add(900,r2)
    GLib.timeout_add(700,rdy); GLib.MainLoop().run()
def qt():
    from PyQt5 import QtWidgets as Q,QtCore as K,QtGui as G
    a=Q.QApplication([])
    class Can(Q.QWidget):
        def mousePressEvent(s,v):
            if v.button()==1: log(e="down",x=v.x(),y=v.y())
            elif v.button()==2:
                log(e="right"); s.m=Q.QMenu(); s.m.addAction("Item one long",lambda:log(e="menuitem")); s.m.popup(v.globalPos())
            elif v.button()==4: s.d=Q.QWidget(); s.d.setWindowTitle("dialog"); s.d.resize(200,100); Q.QLineEdit(s.d); s.d.show(); log(e="dialog")
        def mouseDoubleClickEvent(s,v): log(e="double")
        def mouseMoveEvent(s,v): log(e="drag",x=v.x(),y=v.y())
        def mouseReleaseEvent(s,v):
            if v.button()==1: log(e="up",x=v.x(),y=v.y())
        def wheelEvent(s,v): log(e="wheel",d=v.angleDelta().y()/120)
    w=Q.QWidget(); w.setWindowTitle(role); w.resize(W,H)
    b=Q.QPushButton("B",w); b.setGeometry(0,0,W,60); b.clicked.connect(lambda:log(e="click"))
    e=Q.QLineEdit(w); e.setGeometry(0,60,W,40); e.textChanged.connect(lambda t:log(e="text",t=t))
    c=Can(w); c.setGeometry(0,100,W,300)
    for k in ("Ctrl+K","Ctrl+Shift+K"): Q.QShortcut(G.QKeySequence(k),w,(lambda k=k:log(e=k.lower())))
    def fo(o,n): 
        if (o is None)!=(n is None): log(e="focusin" if n else "focusout")
    a.focusChanged.connect(fo)
    w.move(x,y); w.show(); (e if role=="user" else b).setFocus()
    def rdy():
        p=w.mapToGlobal(K.QPoint(0,0)); log(e="ready",x=p.x(),y=p.y(),xid=int(w.winId()))
    K.QTimer.singleShot(700,rdy); a.exec_()
globals()[kind]()
