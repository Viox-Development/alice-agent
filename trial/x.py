import random, struct, time
from Xlib import X, display, XK
from Xlib.protocol import rq
from Xlib.ext import xtest
XI="XInputExtension"
class QV(rq.ReplyRequest):
    _request=rq.Struct(rq.Card8('opcode'),rq.Opcode(47),rq.RequestLength(),rq.Card16('a'),rq.Card16('b'))
    _reply=rq.Struct(rq.ReplyCode(),rq.Pad(1),rq.Card16('sequence_number'),rq.ReplyLength(),rq.Card16('a'),rq.Card16('b'),rq.Pad(20))
class Hier(rq.Request):
    _request=rq.Struct(rq.Card8('opcode'),rq.Opcode(43),rq.RequestLength(),rq.Card8('n'),rq.Pad(3),rq.Binary('data'))
class SetCP(rq.Request):
    _request=rq.Struct(rq.Card8('opcode'),rq.Opcode(44),rq.RequestLength(),rq.Card32('win'),rq.Card16('dev'),rq.Pad(2))
class QD(rq.ReplyRequest):
    _request=rq.Struct(rq.Card8('opcode'),rq.Opcode(48),rq.RequestLength(),rq.Card16('dev'),rq.Pad(2))
    _reply=rq.Struct(rq.ReplyCode(),rq.Pad(1),rq.Card16('sequence_number'),rq.ReplyLength(),rq.Card16('n'),rq.Pad(22),rq.Binary('data'))
def devices(d):
    b=bytes(QD(display=d.display,opcode=d.display.get_extension_major(XI),dev=0).data); out=[]; p=0
    r=QD(display=d.display,opcode=d.display.get_extension_major(XI),dev=0); b=bytes(r.data)
    for _ in range(r.n):
        i,u,a,nc,nl,en=struct.unpack_from("=HHHHHB",b,p); p+=12; name=b[p:p+nl].decode(); p+=(nl+3)&~3
        for _ in range(nc): p+=struct.unpack_from("=HH",b,p)[1]*4
        out.append((i,u,a,name))
    return out
def op(d): return d.display.get_extension_major(XI)
def add(d,name):
    n=name.encode(); n+=b"\0"*(-len(n)%4); Hier(display=d.display,opcode=op(d),n=1,data=struct.pack("=HHHBB",1,2+len(n)//4,len(name),1,1)+n); d.sync()
    return next(x for x in devices(d) if x[3]==name+" pointer")[0], next(x for x in devices(d) if x[3]==name+" keyboard")[0]
def remove(d,i): Hier(display=d.display,opcode=op(d),n=1,data=struct.pack("=HHHBBHH",2,3,i,2,0,0,0)); d.sync()
def client_pointer(d,win,dev): SetCP(display=d.display,opcode=op(d),win=win,dev=dev); d.sync()
def open_():
    d=display.Display(); d.query_extension(XI); q=QV(display=d.display,opcode=op(d),a=2,b=2); return d
class CP(rq.Request):
    _request=rq.Struct(rq.Card8('opcode'),rq.Opcode(57),rq.RequestLength(),rq.Card16('dev'),rq.Card8('mode'),rq.Card8('fmt'),rq.Card32('prop'),rq.Card32('type'),rq.Card32('n'),rq.Binary('data'))
def enable(d,dev,on): CP(display=d.display,opcode=op(d),dev=dev,mode=0,fmt=8,prop=d.intern_atom("Device Enabled"),type=19,n=1,data=bytes([on,0,0,0])); d.sync()
