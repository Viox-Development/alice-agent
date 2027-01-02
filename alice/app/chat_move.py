"""Moving a chat between this PC and the account's cloud (#1055), the PC's side: "Continue in the cloud" and "Continue on
this PC" in a chat's menu, on the desktop and on a phone that is connected to this PC.

  GET  /api/session/move                 {ok, signed_in, chats}: the account's cloud chats, for a phone, which can't ask the
                                         cloud and the PC at once. No network call without an account.
  POST /api/session/move {id, to, agree} to "cloud" or "pc". {ok, sid, existing}: the chat goes on as `sid` there.
                                         code "ask": nothing happened yet, the answer's text wants a yes first (agree: true).

Everything goes over the PC's signed calls to its own account's core (alice/account/client.py, cloud_moves.py). The order
keeps a chat whole whatever fails in between: first the new chat is there, then the old one is closed for writing. A move
that is asked for again finds the chat it already made. While a chat moves, nothing can be written in it here.
"""

from __future__ import annotations

import base64
import platform
from typing import Any

from alice import hosts, moves
from alice import session as sess
from alice.account import client as cl
from alice.account.cloud_app import MAX_PIECE, SID_RX
from alice.app import cloud_chats
from alice.i18n import _

TRIES = 2  # a call whose answer got lost is made once more at once: every one of them can be repeated


class Refused(Exception):
    def __init__(self, status: int, error: str, code: str, **more: Any):
        super().__init__(error)
        self.status, self.body = status, {"ok": False, "error": error, "code": code, **more}


def _pc_name() -> str:
    return (platform.node() or "PC")[:moves.MAX_NAME]


def _call(account: Any, method: str, op: str, data: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    """One call to the account's core: its status and its answer. Refused when nobody answers."""
    status, answer = 0, None
    for _try in range(TRIES):
        try:
            status, answer = account.app(method, op, data)
        except cl.AccountClientError as e:
            if e.status == 401:
                raise Refused(401, _("This PC's account sign-in ended; sign in again in Settings."), "signed_out") from None
            status, answer = 0, None
        if status and status < 500 or status == 507:
            break
    if not isinstance(answer, dict) or not status or status >= 500 and status != 507:
        raise Refused(502, _("Can't reach your cloud ALICE right now. The chat stays where it was; try again later."),
                      "unreachable")
    return status, answer


def _said(status: int, answer: dict[str, Any]) -> Refused:
    """What the core refused, in the user's words."""
    code = str(answer.get("code") or "")
    text = {
        "busy": _("ALICE is still working in this chat. Wait until she is done, or stop her."),
        "changed": _("Something new was said in this chat while it moved, so it stays where it was. Try again."),
        "empty": _("This chat has no messages yet."),
        "too_large": _("This chat is too long to move."),
        "full": _("Your cloud ALICE is full. Delete old cloud chats to make room."),
        "no_chat": _("No such chat."),
        "not_found": _("Your account's server can't move chats yet. It needs a newer ALICE."),
        "file_gone": _("The chat didn't arrive whole. Try again."),
    }.get(code) or _("The chat couldn't be moved: {error}", error=str(answer.get("error") or status)[:200])
    return Refused(status if 400 <= status < 600 else 502, text, code or "failed")


def _elsewhere(to: dict[str, str]) -> Refused:
    return Refused(409, _("This chat continues on {name}. Here it can only be read.", name=to["name"] or _("another computer")),
                   "moved", moved_to=to)


def view(state: Any) -> dict[str, Any]:
    account = cloud_chats.account_of(state)
    _status, rows = cloud_chats.call(account, "GET", "sessions")
    return {"ok": True, "signed_in": account is not None, "chats": rows if isinstance(rows, list) else []}


def run(state: Any, d: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    sid, to = str(d.get("id") or ""), d.get("to")
    try:
        if to not in ("cloud", "pc") or not SID_RX.fullmatch(sid):
            raise Refused(400, _("No such chat."), "bad_request")
        account = cloud_chats.account_of(state)
        if account is None:
            raise Refused(409, _("Sign this PC in to your ALICE account to use cloud chats."), "no_account")
        with state._chats_lock:
            if sid in state.moving:
                raise Refused(409, _("This chat is moving right now."), "moving")
            state.moving.add(sid)
        try:
            return 200, (_to_cloud(state, account, sid, d.get("agree") is True) if to == "cloud" else _to_pc(state, account, sid))
        finally:
            state.moving.discard(sid)
    except Refused as e:
        return e.status, e.body


# ------------------------------------------------------------------------------------------------- to the cloud
def _idle(state: Any, sid: str) -> Any:
    """The chat if it is open; Refused while anything in it works, waits or is planned."""
    from alice import work
    from alice.tools import monitor, shell

    if not moves.kept(sid) and state.find_chat(sid) is None:
        raise Refused(404, _("No such chat."), "no_chat")
    meta = sess.load_meta().get(sid) or {}
    if sid in (work.main_sid(), sess.LIVE_SID) or isinstance(meta.get("task"), dict) or isinstance(meta.get("channel"), dict):
        raise Refused(409, _("ALICE's main chat, scenes and task chats stay on this PC. Only a chat of your own can move."), "stays")
    chat = state.find_chat(sid)
    if chat is not None and chat.ui.pending:
        raise Refused(409, _("ALICE is waiting for your answer in this chat. Answer her first, then move it."), "asks")
    if chat is not None and (chat.busy or chat.working or shell.pending(chat.ctx)) or state.resumer.planned(sid) or monitor.running(sid):
        raise Refused(409, _("ALICE is still working in this chat. Wait until she is done, or stop her."), "busy")
    return chat


def _upload(account: Any, data: bytes) -> str:
    fid, at = "", 0
    while True:
        piece = base64.b64encode(data[at:at + MAX_PIECE]).decode("ascii")
        body = {"id": fid, "offset": at, "data": piece} if fid else {"name": "chat.json.z", "size": len(data), "data": piece}
        status, answer = _call(account, "POST", "upload", body)
        got = answer.get("got")
        if status != 200 or not isinstance(answer.get("id"), str):
            raise _said(status, answer)
        fid = answer["id"]
        if answer.get("done"):
            return fid
        if type(got) is not int or got <= at:
            raise Refused(502, _("The chat didn't arrive whole. Try again."), "file_gone")
        at = got


def _to_cloud(state: Any, account: Any, sid: str, agreed: bool) -> dict[str, Any]:
    there = moves.marks(sid)["moved_to"]
    if there is not None:  # it went before: open that one, unless it was deleted there
        status, answer = _call(account, "GET", f"state?sid={there['sid']}")
        if status == 200:
            return {"ok": True, "sid": there["sid"], "existing": True}
        if answer.get("code") != "no_chat":
            raise _said(status, answer)
    chat = _idle(state, sid)
    if chat is not None:
        mine, messages, cwd, turn = chat.sid, list(chat.agent.messages[1:]), str(chat.ctx.cwd), chat.turn_no
    else:
        # mine: the id as the chat's own file has it, so what the request sent never names a file to read
        mine, messages = sess.load(sid) or ("", [])
        cwd, turn = sess.load_cwd(mine), 0
    if not messages:
        raise Refused(409, _("This chat has no messages yet."), "empty")
    if not agreed:
        raise Refused(409, _("Its messages go to your account's server, which can read them from then on. The files stay on "
                             "this PC, and here the chat can only be read."), "ask")
    try:
        doc = moves.document(mine, messages, cwd, _pc_name())
        doc["messages"] += moves.opening(doc, True)
        data = moves.pack(doc)
    except moves.MoveError:
        raise Refused(413, _("This chat is too long to move."), "too_large") from None
    status, answer = _call(account, "POST", "move/in", {"file": _upload(account, data)})
    new = answer.get("sid")
    if status != 200 or not isinstance(new, str) or not SID_RX.fullmatch(new):
        raise _said(status, answer)
    with state._chats_lock:
        now = _idle(state, sid)
        if now is not None and (now.turn_no != turn if now is chat else now.turn_no):
            # a message slipped in as the move began: it stays here, and the next try replaces the copy
            raise Refused(409, _("Something new was said in this chat while it moved, so it stays where it was. Try again."),
                          "changed")
        sess.set_meta(sid, moved_to={"host": hosts.CLOUD, "sid": new, "name": ""})
    state.publish_status(sid)
    return {"ok": True, "sid": new, "existing": answer.get("existing") is True}


# ------------------------------------------------------------------------------------------------- to this PC
def _to_pc(state: Any, account: Any, sid: str) -> dict[str, Any]:
    here, new = hosts.this_host(), moves.came_from(hosts.CLOUD, sid)
    status, answer = _call(account, "POST", "move/out", {"sid": sid})
    if status != 200:
        raise _said(status, answer)
    there = moves.place(answer.get("moved_to"))
    if there is not None and there["host"] != here:
        raise _elsewhere(there)
    if new and there is not None and there["sid"] == new:
        return {"ok": True, "sid": new, "existing": True}
    # Here already, but the cloud was never told (this PC stopped right then): take it again unless someone wrote in it.
    made = not new or state.find_chat(new) is None and len(moves.since_move((sess.load(new) or ("", []))[1])) <= 1
    if made:
        try:
            doc = moves.unpack(base64.b64decode(str(answer.get("data") or ""), validate=True))
        except moves.MoveError as e:
            raise _said(413, {"code": e.code, "error": str(e)}) from None
        except ValueError:
            raise Refused(502, _("The chat didn't arrive whole. Try again."), "file_gone") from None
        doc["from"] = {"host": hosts.CLOUD, "sid": sid, "name": ""}  # what was asked for, whatever the answer says
        doc["messages"] += moves.opening(doc, False)
        # the id a lost answer may have told the cloud already, else a new one
        new = there["sid"] if there is not None else new or sess.new_session_id()
        state.moving.add(new)
        state.deleted_sids.discard(new)
    try:
        if made:
            moves.store(new, doc, state.chat.ctx.cwd)
        if there is None or there["sid"] != new:
            status, answer = _call(account, "POST", "move/done", {
                "sid": sid, "to": {"host": here, "sid": new, "name": _pc_name()}, "rev": answer.get("rev")})
            if status != 200:
                raise _said(status, answer)
    except BaseException:
        if made:
            moves.drop(new)  # never two chats that both go on; asked again, the move starts over
        raise
    finally:
        state.moving.discard(new)
    return {"ok": True, "sid": new, "existing": not made}
