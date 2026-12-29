"""Signed phone chat API (#1050, #1214 step 2): a phone signed in to the account lists, opens, writes to and follows
its cloud chats with every PC off.

The device signs each /v1/app/api/v1/<op> request like every other account call (alice/account/api.py): the bearer
access token plus X-Alice-Device, X-Alice-Time, X-Alice-Nonce and X-Alice-Proof over the method, the path with its
query, the time, the nonce and the body. Only approved devices get here, and a proof is accepted once. This module is
never an HTTP proxy: it checks the request against the small fixed vocabulary below and hands the account's own core
(alice/account/cloud_chat.py) one typed command over a private socket in that account's home, so a device of one
account can't reach another account's core. The answers have the shapes of the PC's /api/v1, so the bundled phone UI
(alice/app/static/m.js) reads them unchanged:

  GET  hello                         the hello of /api/v1/hello, plus host "cloud"
  GET  sessions                      [{id, title, updated, cwd, pinned, host}]
  GET  state[?sid=]                  the chat's state (session, busy, running, model, mode...); no sid: the latest chat
  GET  history[?sid=][&brief=0|1]    [{type: user|assistant|tool|info, ...}]
  GET  events[?sid=]                 text/event-stream: "data: {json}" frames (a "status" frame first), ": ping"
  GET  models[?sid=]                 {sid, picked, default, providers: [{name, label, models: [{ref, model, ok, status, main}]}]}:
                                     the models this account's cloud chats can use; picked: "" is the default
  POST model    {sid, ref}           {ok, sid, ...state}: the chat's model from now on; ref "": the account's default
  POST new      {detached?}          {ok, sid, ...state}
  POST resume   {id, detached?}      {ok, sid, history, ...state}
  POST send     {sid, text, client_message_id, images?: [base64 picture], files?: [{id, name}]}
                                     {ok, sid, client_message_id, duplicate}; pictures: at most MAX_IMAGES PNG, JPEG,
                                     WebP or GIF of MAX_IMAGE bytes each (#1514); files: ids of finished uploads (#1725)
  POST upload   {name, size, data} then {id, offset, data}, or {id, cancel: true}
                                     {ok, id, got, done}; a file of any kind in pieces of at most MAX_PIECE bytes
                                     (base64), as the PC's /api/upload (alice/app/attachments.py)
  POST stop     {sid?}               {ok}
  POST report   {reason, note?, answer?}  {ok, sent}; an answer the person reported (alice/account/reports.py)
  POST move/in {file}, move/out {sid}, move/done {sid, to, rev}
                                     a chat that moves to or from a PC of the account (alice/account/cloud_moves.py)

A chat that went on on a PC can only be read: its state and its row carry moved_to {host, sid, name}, and a send is refused
with 409 "moved". A chat that came from one carries moved_from.

Errors are {"ok": false, "error": "<words for the user>", "code": "<machine code>"} with 400 (bad request), 401/403
(alice/account/api.py), 404 (no such op or chat), 409 (client_message_id reused for another text), 413, 429 and 503
(the account's core isn't running).
"""
from __future__ import annotations

import base64
import binascii
import json
import re
import socket
import time
import uuid
from contextlib import ExitStack
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl

from alice import hosts
from alice.account.api import Response, load_json

PREFIX = "/v1/app/api/v1/"
GET_OPS: dict[str, set[str]] = {"hello": set(), "sessions": set(), "state": {"sid"}, "history": {"sid", "brief"},
                                "events": {"sid"}, "models": {"sid"}}
POST_OPS: dict[str, set[str]] = {"new": {"detached"}, "resume": {"id", "detached"}, "stop": {"sid"},
                                 "send": {"sid", "text", "client_message_id", "images", "files"},
                                 "upload": {"id", "name", "size", "offset", "data", "cancel"},
                                 "session/delete": {"id"}, "model": {"sid", "ref"}, "here": {"time_zone"},
                                 "report": {"reason", "note", "answer"},  # answered by api.py, never the core
                                 "move/in": {"file"}, "move/out": {"sid"}, "move/done": {"sid", "to", "rev"}}
REF_RX = re.compile(r"[A-Za-z0-9_.-]{1,64}:[^\s\x00-\x1f]{1,200}")  # provider:model
# Chat ids are alice.session.new_session_id()'s: 20261217-170000-k3f9 (older ones end in -2, -3 or nothing).
SID_RX = re.compile(r"[0-9]{8}-[0-9]{6}(?:-[a-z0-9]{1,8})?")
MAX_BODY = 64 * 1024  # a message is at most MAX_TEXT; nothing else in the vocabulary is big
MAX_TEXT = 32 * 1024
MAX_IMAGES = 4  # pictures with one message (#1514)
MAX_IMAGE = 700 * 1024  # bytes of one picture, decoded: the phone scales them down for the cloud
MAX_SEND_BODY = MAX_BODY + MAX_IMAGES * (MAX_IMAGE * 4 // 3 + 64)  # a send with pictures as base64 data URLs
MAX_FILES = 20  # files with one message (#1725)
MAX_PIECE = 700_000  # bytes of one piece of a file, decoded
MAX_UPLOAD_BODY = MAX_PIECE * 4 // 3 + 4096
FILE_RX = re.compile(r"[0-9a-f]{16}")
MAX_REQUEST = MAX_SEND_BODY + 64 * 1024  # one command line to the core
B64_RX = re.compile(r"[A-Za-z0-9+/]+={0,2}")
MAX_FRAME = 16 * 1024 * 1024  # one answer line from the core (a long chat's history)
TIMEOUT = 30.0  # the core answers at once, and sends a keepalive line every KEEPALIVE seconds on an event stream
KEEPALIVE = 10.0
LIVE_CHECK = 5.0  # an open event stream checks this often that the device is still signed in
SOCKET_NAME = "chat.sock"  # Linux: the core's Unix socket in the account's home (0600)
PORT_NAME = "chat.port"  # elsewhere: {"port", "key"} of the core's loopback listener (0600)
# Unix sockets where Python has them (the server); a loopback port with a key elsewhere (development on Windows).
UNIX = hasattr(socket, "AF_UNIX")


class BadRequest(ValueError):
    pass


def error(status: int, message: str, code: str) -> Response:
    return Response(status, {"ok": False, "error": message, "code": code})


def _query(op: str, query: str) -> dict[str, str]:
    try:
        pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=bool(query), max_num_fields=4)
    except ValueError:
        raise BadRequest("Bad query.") from None
    data = dict(pairs)
    if len(data) != len(pairs) or data.keys() - GET_OPS[op]:
        raise BadRequest(f"{op} takes only: {', '.join(sorted(GET_OPS[op])) or 'nothing'}.")
    if data.get("brief", "0") not in ("0", "1"):
        raise BadRequest("brief is 0 or 1.")
    return data


def _body(op: str, body: bytes) -> dict[str, Any]:
    try:
        data = load_json(body)
    except ValueError:
        raise BadRequest("The body must be JSON.") from None
    if not isinstance(data, dict):
        raise BadRequest("The body must be a JSON object.")
    if data.keys() - POST_OPS[op]:
        raise BadRequest(f"{op} takes only: {', '.join(sorted(POST_OPS[op]))}.")
    if not isinstance(data.get("detached", True), bool):
        raise BadRequest("detached is true or false.")
    return data


def command(method: str, path: str, body: bytes) -> dict[str, Any] | None:
    """The core command for one request; None when it isn't in the vocabulary (404), BadRequest when its arguments
    are wrong (400)."""
    target, sep, query = path.partition("?")
    if not target.startswith(PREFIX):
        return None
    op = target[len(PREFIX):]
    if method == "GET" and op in GET_OPS:
        if body:
            raise BadRequest("A GET request has no body.")
        data: dict[str, Any] = _query(op, query)
    elif method == "POST" and op in POST_OPS:
        if sep:
            raise BadRequest("A POST request takes its arguments in the body.")
        data = _body(op, body)
    else:
        return None
    if op == "upload":
        return {"op": op, "sid": "", "upload": check_piece(data)}
    if op == "here":
        zone = data.get("time_zone")
        if not isinstance(zone, str) or len(zone) > 100:
            raise BadRequest("time_zone is a zone's name, such as Europe/Istanbul.")
        return {"op": op, "sid": "", "time_zone": zone}
    if op == "move/in":
        if not isinstance(data.get("file"), str) or not FILE_RX.fullmatch(data["file"]):
            raise BadRequest("file is a finished upload.")
        return {"op": op, "sid": "", "file": data["file"]}
    sid = data.get("id" if op in ("resume", "session/delete") else "sid", "")
    if not isinstance(sid, str) or (sid and not SID_RX.fullmatch(sid)):
        raise BadRequest("Bad chat id.")
    if not sid and op in ("resume", "send", "session/delete", "model", "move/out", "move/done"):
        raise BadRequest("A chat id is required.")
    args: dict[str, Any] = {"op": op, "sid": sid}
    if op == "model":
        ref = data.get("ref")
        if not isinstance(ref, str) or (ref and not REF_RX.fullmatch(ref)):
            raise BadRequest("ref is a model from the list, or empty for the default.")
        args["ref"] = ref
    if op == "move/done":
        to = data.get("to")
        if not isinstance(to, dict) or to.keys() != {"host", "sid", "name"} or not all(isinstance(v, str) for v in to.values()) \
                or not hosts.is_pc(to["host"]) or not SID_RX.fullmatch(to["sid"]) or type(data.get("rev")) is not int:
            raise BadRequest("to is the chat on the PC, and rev what move/out said.")
        args.update(to={**to, "name": to["name"][:60]}, rev=data["rev"])
    if op == "history":
        args["brief"] = data.get("brief") == "1"
    if op == "send":
        text, mid = data.get("text"), data.get("client_message_id")
        if not isinstance(text, str) or not (text.strip() or data.get("images") or data.get("files")):
            raise BadRequest("The message is empty.")
        try:
            size = len(text.encode("utf-8"))
        except UnicodeEncodeError:  # a lone surrogate from a broken client: it can't be stored or sent on
            raise BadRequest("The message isn't valid text.") from None
        if size > MAX_TEXT:
            raise BadRequest("The message is too long.")
        files = check_files(data.get("files", []))
        images = check_images(data.get("images", []))
        if not text.strip() and images and not files:
            text = "Look at this image."
        try:
            if not isinstance(mid, str) or str(uuid.UUID(mid)) != mid.lower():
                raise ValueError
        except ValueError:
            raise BadRequest("client_message_id must be a UUID (the same one when a send is retried).") from None
        args.update(text=text, client_message_id=mid.lower(), images=images, files=files)
    return args


def check_files(files: Any) -> list[dict[str, str]]:
    """The files of a send: finished uploads by their id, with the name the page showed."""
    if not isinstance(files, list):
        raise BadRequest("files is a list of uploaded files.")
    if len(files) > MAX_FILES:
        raise BadRequest(f"At most {MAX_FILES} files with one message.")
    out = []
    for f in files:
        if not isinstance(f, dict) or f.keys() - {"id", "name"} or not isinstance(f.get("id"), str) \
                or not FILE_RX.fullmatch(f["id"]) or not isinstance(f.get("name", ""), str) or len(f.get("name", "")) > 1024:
            raise BadRequest("A file is {id, name}, with the id its upload gave.")
        out.append({"id": f["id"], "name": f.get("name", "")})
    return out


def check_piece(data: dict[str, Any]) -> dict[str, Any]:
    """One request of an upload; what it does with it is the core's (alice/app/attachments.py)."""
    fid, piece = data.get("id"), data.get("data", "")
    if fid is not None and (not isinstance(fid, str) or not FILE_RX.fullmatch(fid)):
        raise BadRequest("Bad file id.")
    if "cancel" in data:
        if data["cancel"] is not True or fid is None:
            raise BadRequest("cancel takes the id of a file.")
        return {"id": fid, "cancel": True}
    if not isinstance(piece, str) or (piece and not B64_RX.fullmatch(piece)) or len(piece) * 3 // 4 > MAX_PIECE + 2:
        raise BadRequest(f"data is at most {MAX_PIECE} bytes as base64.")
    if fid is not None:
        if type(data.get("offset")) is not int:
            raise BadRequest("offset is the number of bytes already sent.")
        return {"id": fid, "offset": data["offset"], "data": piece}
    if not isinstance(data.get("name"), str) or len(data["name"]) > 1024 or type(data.get("size")) is not int:
        raise BadRequest("An upload starts with the file's name and size.")
    return {"name": data["name"], "size": data["size"], "data": piece}


def check_images(images: Any) -> list[str]:
    """The pictures of a send as base64, each checked: its bytes are a PNG, JPEG, WebP or GIF picture (a data: URL's
    own label is not trusted), within the size limits. The phone sends bare base64, as to the PC; a data URL is taken
    too. Anything else is refused, never dropped (BadRequest)."""
    from alice.mediatype import sniff

    if not isinstance(images, list):
        raise BadRequest("images is a list of pictures.")
    if len(images) > MAX_IMAGES:
        raise BadRequest(f"At most {MAX_IMAGES} pictures with one message.")
    out = []
    for item in images:
        b64 = item.split(",", 1)[1] if isinstance(item, str) and item.startswith("data:image/") and "," in item else item
        if not isinstance(b64, str) or not B64_RX.fullmatch(b64):
            raise BadRequest("A picture must be base64 PNG, JPEG, WebP or GIF data.")
        if len(b64) * 3 // 4 > MAX_IMAGE + 2:
            raise BadRequest("A picture is too large.")
        try:
            raw = base64.b64decode(b64, validate=True)
        except (binascii.Error, ValueError):
            raise BadRequest("A picture isn't valid base64.") from None
        if len(raw) > MAX_IMAGE:
            raise BadRequest("A picture is too large.")
        if sniff(raw) not in ("image/png", "image/jpeg", "image/webp", "image/gif"):  # never SVG or anything else
            raise BadRequest("A picture must be a PNG, JPEG, WebP or GIF picture.")
        out.append(b64)
    return out


def account_home(root: Path, account: str) -> Path:
    """The home of one account under the server root, the only place its core listens. Never the local account."""
    if account == hosts.LOCAL_ACCOUNT:
        raise ValueError("no cloud chats for the local account")
    home = hosts.account_home(account, root)
    if hosts.is_closed(account, root):
        raise OSError("the account is being emptied or was removed")
    if home.is_symlink() or not home.is_dir():
        raise OSError("no such account folder")
    return home


def connect(home: Path) -> tuple[socket.socket, str]:
    """A connection to the account core's chat listener, and the key to send with the command (loopback port only).
    No TCP port discovery beyond the account's own 0600 file, no redirects, no fallback to a PC."""
    if UNIX:
        path = home / SOCKET_NAME
        if path.is_symlink() or not path.is_socket():
            raise OSError("the account's core isn't listening")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(TIMEOUT)
            sock.connect(str(path))
        except OSError:
            sock.close()
            raise
        return sock, ""
    info = json.loads((home / PORT_NAME).read_text(encoding="utf-8"))
    port, key = int(info["port"]), str(info["key"])
    if not 0 < port < 65536 or len(key) < 32:
        raise ValueError("bad chat endpoint")
    return socket.create_connection(("127.0.0.1", port), timeout=TIMEOUT), key


class EventStream:
    """The core's event lines as SSE frames. The HTTP writer iterates it and always closes it."""

    def __init__(self, resources: ExitStack, reader: Any, live: Callable[[], bool]):
        self.resources, self.reader, self.live = resources, reader, live

    def __iter__(self) -> Iterator[bytes]:
        checked = time.monotonic()
        while True:
            line = self.reader.readline(MAX_FRAME + 1)
            if not line.endswith(b"\n") or len(line) > MAX_FRAME:
                return  # the core closed the stream or sent something broken
            if time.monotonic() - checked >= LIVE_CHECK:
                # An open stream must not outlive a sign-out, a revoked device or an expired token.
                try:
                    if not self.live():
                        return
                except Exception:  # noqa: BLE001 - can't tell (the store is closing): end the stream
                    return
                checked = time.monotonic()
            yield b": ping\n\n" if line == b"\n" else b"data: " + line + b"\n"

    def close(self) -> None:
        self.resources.close()


WAKE_WAIT = 30.0  # seconds a request waits for a sleeping core to start (alice/cloud.py Supervisor, #1271)


def _connect_waking(home: Path) -> tuple[socket.socket, str]:
    """connect(), after noting the request (cloud.wake): an account whose core sleeps gets it started by the server's
    next look, and the request waits for it instead of failing."""
    from alice import cloud

    cloud.wake(home)
    end = time.monotonic() + WAKE_WAIT
    while True:
        try:
            return connect(home)
        except OSError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.5)


def dispatch(root: Path | None, account: str, method: str, path: str, body: bytes,
             live: Callable[[], bool]) -> Response:
    """One signed, approved request of `account` (alice/account/api.py checked the device) to that account's core."""
    op = path.split("?", 1)[0].removeprefix(PREFIX)
    if len(body) > {"send": MAX_SEND_BODY, "upload": MAX_UPLOAD_BODY}.get(op, MAX_BODY):
        return error(413, "The request is too large.", "too_large")
    try:
        args = command(method, path, body)
    except BadRequest as e:
        return error(400, str(e), "bad_request")
    if args is None:
        return error(404, "Not found.", "not_found")
    down = error(503, "Your cloud ALICE isn't running right now; try again in a minute.", "core_down")
    if root is None:
        return down
    with ExitStack() as stack:
        try:
            sock, key = _connect_waking(account_home(root, account))
            stack.callback(sock.close)
            reader = sock.makefile("rb")
            stack.callback(reader.close)
            line = json.dumps({**args, "account": account, "key": key}).encode() + b"\n"
            if len(line) > MAX_REQUEST:
                return error(413, "The request is too large.", "too_large")
            sock.sendall(line)
            answer = reader.readline(MAX_FRAME + 1)
            if not answer.endswith(b"\n") or len(answer) > MAX_FRAME:
                return down
            status, result = json.loads(answer)
            if not isinstance(status, int) or not 200 <= status < 600:
                return down
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            return down
        if status == 200 and args["op"] == "events":
            return Response(200, {}, EventStream(stack.pop_all(), reader, live))
        return Response(status, result)


def write_response(handler: BaseHTTPRequestHandler, response: Response) -> None:
    """An answer of /v1/app/: JSON, or an event stream written frame by frame and flushed at once (no buffering here;
    Caddy passes it on with flush_interval -1)."""
    stream = response.stream
    try:
        handler.send_response(response.status)
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Strict-Transport-Security", "max-age=31536000")
        handler.send_header("X-Content-Type-Options", "nosniff")
        handler.send_header("X-Alice-Api-Version", "1")
        if stream is None:
            data = json.dumps(response.body, ensure_ascii=False).encode("utf-8", "replace")
            handler.send_header("Content-Type", "application/json; charset=utf-8")
            handler.send_header("Content-Length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return
        handler.connection.settimeout(TIMEOUT)  # a reader that stops reading doesn't hold the thread forever
        handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
        handler.send_header("X-Accel-Buffering", "no")
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.flush()
        for frame in stream:
            handler.wfile.write(frame)
            handler.wfile.flush()
    except OSError:
        pass  # the device went away
    finally:
        if stream is not None:
            stream.close()
        if stream is not None:
            handler.close_connection = True
