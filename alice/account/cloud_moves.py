"""Chats that move to and from the account's cloud, the core's side (#1055; alice/moves.py says what travels).

The PC asks for each step, over the same signed calls as every cloud chat request (alice/account/cloud_app.py):

  move/in   {file}                     a PC's chat, uploaded in pieces like any file before: kept as a new chat here.
                                       {ok, sid, existing}. The same chat again is the same chat here: it is replaced while
                                       nobody has written in it (existing false), else left as it is (existing true).
  move/out  {sid}                      {ok, data, rev, moved_to}: the chat, packed. Nothing changes here yet.
  move/done {sid, to, rev}             the PC has it now, as `to`: the chat here can only be read from now on. Refused when
                                       something was written since move/out (its rev), so nothing said is left behind.
"""

from __future__ import annotations

import base64
from typing import Any

from alice import hosts, moves
from alice import session as sess


def _no(status: int, text: str, code: str, **more: Any) -> tuple[int, Any]:
    return status, {"ok": False, "error": text, "code": code, **more}


def refusal(sid: str) -> tuple[int, Any] | None:
    """Why nothing can be written in this chat any more, or None."""
    to = moves.marks(sid)["moved_to"]
    if to is None:
        return None
    return _no(409, f"This chat continues on {to['name'] or 'your computer'}. Here it can only be read.", "moved", moved_to=to)


def take_in(hub: Any, fid: str) -> tuple[int, Any]:
    from alice.app import attachments

    full = hub._room()
    if full:
        return _no(507, full, "full")
    src = attachments.find(fid)
    try:
        if src is None:
            return _no(409, "The chat didn't arrive whole. Try again.", "file_gone")
        if src.stat().st_size > moves.MAX_PACKED:
            return _no(413, "This chat is too long to move.", "too_large")
        doc = moves.unpack(src.read_bytes())
    except moves.MoveError as e:
        return _no(413 if e.code == "too_large" else 400, str(e), e.code)
    finally:
        if src is not None:
            attachments.upload({"id": fid, "cancel": True})
    origin = doc["from"]
    if not hosts.is_pc(origin["host"]):
        return _no(400, "Only a computer's chat can move here.", "bad_request")
    with hub.lock:  # one at a time: two requests for the same chat never make two
        sid = moves.came_from(origin["host"], origin["sid"])
        if sid and not hub._known(sid):
            sid = ""
        used = sid and (hub._turns(sid) or moves.marks(sid)["moved_to"])
        if not used:
            sid = sid or sess.new_session_id()
            moves.store(sid, doc, hub.home / "workspace" / sid, account=hub.account)
            hub._keep(sid, doc["title"] or doc["auto_title"])
            chat = hub.live.pop(sid, None)
            if chat is not None:
                chat.close()
    return 200, {"ok": True, "sid": sid, "existing": bool(used)}


def give_out(hub: Any, sid: str) -> tuple[int, Any]:
    with hub.lock:
        if sid in hub._running():
            return _no(409, "ALICE is still working in this chat. Wait until she is done, or stop her.", "busy")
        rev = hub._turns(sid)
        loaded = sess.load(sid) if moves.kept(sid) else None
    if not loaded or not loaded[1]:
        return _no(409, "This chat has no messages yet.", "empty")
    try:
        # the id as the chat's own file has it, so what the request sent never names a file to read
        data = moves.pack(moves.document(loaded[0], loaded[1], sess.load_cwd(loaded[0]), ""))
    except moves.MoveError as e:
        return _no(413 if e.code == "too_large" else 500, str(e), e.code)
    return 200, {"ok": True, "sid": sid, "data": base64.b64encode(data).decode("ascii"), "rev": rev,
                 "moved_to": moves.marks(sid)["moved_to"]}


def gone(hub: Any, sid: str, to: dict[str, str], rev: int) -> tuple[int, Any]:
    with hub.lock:
        now = moves.marks(sid)["moved_to"]
        if now is not None and now["host"] != to["host"]:
            return refusal(sid) or _no(409, "This chat has moved.", "moved")
        if sid in hub._running() or hub._turns(sid) != rev:
            return _no(409, "Something new was said in this chat while it moved. Try again.", "changed")
        sess.set_meta(sid, moved_to=to)
        state = hub.status(sid)
    hub.publish(sid, "status", **state)
    return 200, {"ok": True}
