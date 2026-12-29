"""Text files (.txt, .md, .json, source code...) can be attached to a chat message (#1069). Every other kind of file:
tests/test_attach_any_file.py.

Every attach path used to know only images: the desktop + picker and the window's drop handler both ended in
addImageFile, which returned at once for anything that wasn't image/*, so a .txt file vanished without a word, and
the phone's + opened the gallery only. The pages' code runs here in node with fake files and a fake page."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time

import httpx
import pytest

from alice.app import attachments
from alice.app.server import STATIC, AppServer, AppState
from tests.conftest import FakeProvider, make_config

# ------------------------------------------------------------------ the server: /api/send with files


@pytest.fixture
def app(workdir):
    cfg = make_config({"brain": ["a:m"], "fast": ["a:m"], "vision": ["a:m"]})
    prov = FakeProvider("a", [])
    state = AppState(cfg, workdir, "auto", provider_factory=lambda pc: prov)
    srv = AppServer(state).start()
    client = httpx.Client(base_url=srv.url.split("/?")[0], headers={"X-Alice-Token": state.token}, timeout=10)
    yield state, client, prov
    srv.stop()


def _until_status(state):
    q = state.bus.subscribe()
    seen: list[dict] = []

    def run():
        end = time.time() + 10
        while time.time() < end:
            try:
                ev = q.get(timeout=0.2)
            except Exception:  # noqa: BLE001
                continue
            seen.append(ev)
            if ev["type"] == "status":
                return

    t = threading.Thread(target=run)
    t.start()
    return seen, t


def _user_prompt(prov) -> str:
    msg = next(m for m in reversed(prov.calls[0]["messages"]) if m["role"] == "user")  # [0]: the turn, not later suggestions
    c = msg["content"]
    return c if isinstance(c, str) else next(p["text"] for p in c if p.get("type") == "text")


def test_a_text_file_reaches_the_model_and_the_chat_shows_only_its_name(app):
    state, client, prov = app
    prov.script.append("okudum")
    events, t = _until_status(state)
    r = client.post("/api/send", json={"text": "özetle", "files": [{"name": "notlar.txt", "text": "satır bir\nsatır iki"}]})
    assert r.json()["ok"]
    t.join()
    prompt = _user_prompt(prov)
    assert prompt.startswith("özetle\n\n")
    assert re.search(r'<attached_file id="(\w+)" name="notlar.txt" kind="text">\nsatır bir\nsatır iki\n'
                     r'</attached_file id="\1">', prompt)
    user = next(e for e in events if e["type"] == "user")
    assert user["text"] == "özetle\n\nAttached: notlar.txt" and "satır bir" not in user["text"]
    hist = client.get("/api/history").json()
    assert hist[0]["type"] == "user" and hist[0]["text"] == "özetle\n\nAttached: notlar.txt"


def test_a_file_alone_is_a_message(app):
    state, client, prov = app
    prov.script.append("tamam")
    events, t = _until_status(state)
    assert client.post("/api/send", json={"text": "", "files": [{"name": "a.json", "text": "{}"}]}).json()["ok"]
    t.join()
    prompt = _user_prompt(prov)
    assert prompt.startswith("Look at the attached file.\n\n") and 'name="a.json"' in prompt
    assert next(e for e in events if e["type"] == "user")["text"] == "Attached: a.json"


def test_too_large_or_binary_files_get_a_clear_error(app):
    _, client, prov = app
    big = {"name": "huge.log", "text": "x" * (attachments.MAX_CHARS + 1)}
    r = client.post("/api/send", json={"text": "bak", "files": [big]})
    assert r.status_code == 400 and "huge.log" in r.json()["error"] and "KB" in r.json()["error"]
    r = client.post("/api/send", json={"text": "bak", "files": [{"name": "x.txt", "text": "a\x00b"}]})
    assert r.status_code == 400 and "x.txt" in r.json()["error"]
    assert not prov.calls


def test_a_file_sent_while_working_is_not_steered_in(app):
    state, client, _ = app
    state.chat.queued = True  # a turn is starting or running
    r = client.post("/api/send", json={"text": "şuna da bak", "files": [{"name": "a.txt", "text": "x"}]})
    assert r.status_code == 409 and "running right now" in r.json()["error"]
    assert not state.agent._inbox  # the page queues it for after the work instead


def test_clean_files_checks_names_and_limits():
    files, err = attachments.clean_files([{"name": 'C:\\Users\\h\\"kötü"<ad>.md', "text": "t"}])
    assert err is None and files == [{"name": "kötüad.md", "text": "t"}]
    assert attachments.clean_files("nope")[1]
    assert attachments.clean_files([{"name": "a", "text": 3}])[1]
    many = [{"name": f"{i}.txt", "text": "x"} for i in range(attachments.MAX_FILES + 1)]
    assert attachments.clean_files(many)[1]
    half = attachments.MAX_CHARS - 1
    files, bad = attachments.clean_files([{"name": f"{i}.txt", "text": "x" * half} for i in range(3)])
    assert bad is None and "path" in files[2]  # too much together: kept, and read from there
    assert attachments.clean_files(None) == ([], None)


# ------------------------------------------------------------------ the pages, in node

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node yok")


def _part(src: str, start: str, end: str) -> str:
    i = src.index(start)
    return src[i:src.index(end, i) + len(end)]


FAKES = (
    "const _ = (s, v) => s.replace(/\\{(\\w+)\\}/g, (m, k) => (v && k in v ? v[k] : m));"
    "const toasts = [], images = [];"
    "const toast = (m) => toasts.push(m);"
    "class FakeFile { constructor(name, type, text) { this.name = name; this.type = type; this._t = text;"
    "  this.size = Buffer.byteLength(text); } async text() { return this._t; } }"
    "const listeners = {}; const elements = {};"
    "const node = (id) => elements[id] || (elements[id] = { id, value: 'x', hidden: true, clicked: 0, files: [],"
    "  addEventListener(t, f) { listeners[id + ':' + t] = f; }, click() { this.clicked++; } });"
    "const $ = (sel) => node(sel.replace('#', ''));"
    "const window = { addEventListener(t, f) { listeners['window:' + t] = f; } };"
    "const tick = () => new Promise((r) => setTimeout(r, 20));"
)


def _node(js: str) -> dict:
    p = subprocess.run(["node", "-e", js], capture_output=True, text=True, encoding="utf-8", timeout=30)
    assert p.returncode == 0, p.stderr[-1200:]
    return json.loads(p.stdout.strip().splitlines()[-1])


def _desktop(script: str) -> dict:
    ui = (STATIC / "ui.js").read_text(encoding="utf-8")
    attach = (STATIC / "attach.js").read_text(encoding="utf-8")
    add_files = _part(ui, "function dropFile(f) {", "}\n") + _part(ui, "function addFiles(files) {", "\n}\n")
    wiring = _part(ui, '$("#attachBtn").addEventListener', '\n});\n')  # + button, picker, drag counters and drop
    return _node(
        FAKES + attach.replace('"use strict";', "")
        + "const S = {textFiles: [], attachments: []}; let drawn = 0; const drawAttachments = () => { drawn++; };"
        + "const addImageFile = (f) => images.push(f.name);"
        + f"{add_files}\n{wiring}\n(async () => {{ {script} }})();"
    )


@needs_node
def test_desktop_picker_attaches_a_txt_file_and_keeps_images_working():
    out = _desktop(
        "listeners['attachBtn:click'](); const inp = $('#fileInput');"
        "inp.files = [new FakeFile('notes.txt', 'text/plain', 'merhaba'), new FakeFile('p.png', 'image/png', '..')];"
        "listeners['fileInput:change']({target: inp}); await tick();"
        "console.log(JSON.stringify({picked: inp.clicked, reset: inp.value, files: S.textFiles.map((f) => ({name: f.name, size: f.size, text: f.text})), images, toasts}));"
    )
    assert out["picked"] == 1 and out["reset"] == ""
    assert out["files"] == [{"name": "notes.txt", "size": 7, "text": "merhaba"}] and out["images"] == ["p.png"] and not out["toasts"]


@needs_node
def test_desktop_drop_takes_text_files_even_with_an_empty_mime_type():
    # Windows often reports "" (or application/octet-stream) for .md, .log and source files: the extension decides.
    out = _desktop(
        "const files = [new FakeFile('README.md', '', '# Başlık'), new FakeFile('app.log', 'application/octet-stream', 'ok'),"
        " new FakeFile('main.py', '', 'print(1)'), new FakeFile('Makefile', '', 'all:')];"
        "let prevented = 0;"
        "listeners['window:drop']({preventDefault() { prevented++; }, dataTransfer: {files}}); await tick();"
        "console.log(JSON.stringify({prevented, names: S.textFiles.map((f) => f.name), toasts, hidden: $('#dropzone').hidden}));"
    )
    assert out == {"prevented": 1, "names": ["README.md", "app.log", "main.py", "Makefile"], "toasts": [],
                   "hidden": True}


@needs_node
def test_desktop_attach_limit_counts_files_already_attached():
    out = _desktop(
        "S.textFiles = Array.from({length: ATTACH_FILES_MAX - 1}, (x, i) => i).map((i) => ({name: i + '.txt', text: ''}));"
        "const files = [new FakeFile('5.txt', 'text/plain', 'a'), new FakeFile('6.txt', 'text/plain', 'b')];"
        "listeners['window:drop']({preventDefault() {}, dataTransfer: {files}}); await tick();"
        "console.log(JSON.stringify({n: S.textFiles.length, toasts}));"
    )
    assert out["n"] == attachments.MAX_FILES and len(out["toasts"]) == 1 and "at most 20" in out["toasts"][0]


def test_desktop_picker_hides_no_kind_of_file():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    assert "accept" not in html.split('id="fileInput"')[0].rsplit("<input", 1)[1]
    assert html.index("/static/attach.js") < html.index("/static/ui.js")


@needs_node
def test_phone_plus_offers_a_file_and_sends_it():
    m = (STATIC / "m.js").read_text(encoding="utf-8")
    attach = (STATIC / "attach.js").read_text(encoding="utf-8")
    menu = _part(m, "async function attachMenu() {", '$("#imgPick").addEv').removesuffix('$("#imgPick").addEv')  # attachMenu, addFiles, paste, drop and the filePick wiring
    out = _node(
        FAKES + attach.replace('"use strict";', "")
        + "const S = {files: [], images: []}; const drawAttachments = () => {}; const updateComposer = () => {};"
        + "const document = { addEventListener() {} }; const addImageBlob = (f) => images.push(f.name); let asked = null;"
        + "const pickSheet = async (title, sub, opts) => { asked = opts.map((o) => o[0]); return 'file'; };"
        + f"{menu}\n(async () => {{"
        "await attachMenu(); const inp = $('#filePick');"
        "inp.files = [new FakeFile('liste.csv', '', 'a,b'), new FakeFile('foto.jpg', 'image/jpeg', '..')];"
        "listeners['filePick:change']({target: inp}); await tick();"
        "console.log(JSON.stringify({asked, opened: inp.clicked, files: S.files.map((f) => ({name: f.name, size: f.size, text: f.text})), images, toasts}));"
        "})();"
    )
    assert out["asked"] == ["image", "file"] and out["opened"] == 1
    assert out["files"] == [{"name": "liste.csv", "size": 3, "text": "a,b"}] and out["images"] == ["foto.jpg"]
    assert not out["toasts"]
    send = _part(m, "async function send() {", "\n}\n")
    assert "{ text, images, files, sid, " in send and "S.files = S.files.filter(" in send


def test_phone_page_has_the_file_picker_and_its_plus_button_opens_the_menu():
    html = (STATIC / "m.html").read_text(encoding="utf-8")
    assert 'id="filePick"' in html and html.index("/static/attach.js") < html.index("/static/m.js")
    src = (STATIC / "dm.js").read_text(encoding="utf-8")
    assert "attachMenu();" in src and '$("#imgPick").click(); });' not in src


def test_a_tasks_reply_takes_files_and_dictation():
    """The task page's reply box has a working + and microphone; what is attached goes to the task's own chat."""
    page = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "lumiere.js").read_text(encoding="utf-8")
    box = page[page.index('id="tpFiles"'):page.index('id="tpSend"')]
    assert all(f'id="{i}"' in box for i in ("tpAttach", "tpPick", "tpReply", "tpMic"))
    assert 'luDictate($("#tpMic"), reply, fit)' in js
    assert 'home: () => "pc"' in js, "a cloud chat open behind must not take the task's files"
    tell = js[js.index("const tell = async"):js.index("const answer = async")]
    assert "attachPayload(rest)" in tell and "sid: w.id" in tell
    assert tell.index("Could not send") < tell.index("reply.value = after("), "a refused reply stays in the box"


def test_a_scheduled_task_s_box_says_that_it_adds_to_the_task():
    """It has nobody to reply to: the words go into what the task does, and the box says that instead of "Reply"."""
    js = (STATIC / "lumiere.js").read_text(encoding="utf-8")
    page = js.split("function taskPage(r) {", 1)[1].split("\n}", 1)[0]
    assert "Add to the task's instructions" in page and "Reply to the task" in page
