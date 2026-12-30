"""The desktop window: a second press or a late answer changes nothing by itself, and what was written is not lost."""

from __future__ import annotations

from tests.test_slash_commands_pages import _run, _src, needs_node
from tests.test_web_page import page, server  # noqa: F401 - the server is a fixture
from tests.test_window_keeps_what_you_wrote import _box

pytestmark = needs_node


def test_a_double_click_on_the_microphone_starts_one_recorder(server):  # noqa: F811
    out = page(server, """
  const made = [];
  p.win.MediaRecorder = class { constructor() { made.push(this); } start() {} stop() {} };
  p.win.navigator.mediaDevices = { getUserMedia: async () => ({ getTracks: () => [] }) };
  const mic = p.$("#micBtn"), box = p.$("#input");
  await Promise.all([p.win.luDictate(mic, box, () => {}), p.win.luDictate(mic, box, () => {})]);
  out.made = made.length;
""")
    assert out["made"] == 1


def test_a_failed_resume_answer_gives_the_buttons_back(server):  # noqa: F811
    out = page(server, """
  p.get("api = async () => ({ ok: false, error: 'no' })");
  const row = p.win.luResumeCard({ id: "c1", at: 1790000000 });
  out.states = [];
  for (const i of [0, 1]) {
    row.querySelectorAll("button")[i].click();
    await p.settle();
    out.states.push(row.querySelectorAll("button").map((b) => b.disabled));
  }
""")
    assert out["states"] == [[False, False], [False, False]]


def test_a_change_while_a_report_is_sent_does_not_enable_send(server):  # noqa: F811
    out = page(server, """
  p.get("api = () => new Promise((ok) => { window.done = ok; })");
  const box = p.doc.createElement("div");
  p.win.reportForm(box, "an answer", () => {});
  box.querySelector("input").checked = true;
  const note = box.querySelector("textarea"), send = button("Send report", box);
  note.fire("input");
  send.click();
  note.fire("input");
  out.sending = send.disabled;
  p.win.done({ ok: false, error: "no" });
  await p.settle();
  out.failed = send.disabled;
""")
    assert out == {"sending": True, "failed": False}


_SUGGESTION = """
  p.get("api = (path, body) => path === '/api/work/action' ? new Promise((ok) => { window.done = ok; }) "
    + ": Promise.resolve({ tasks: [], suggested: [] })");
  p.get("paneRows = () => window.rows");
  const one = { key: "s:1", title: "One", suggestion: { id: "1", prompt: "do", title: "One" } };
  const two = { key: "s:2", title: "Two", suggestion: { id: "2", prompt: "do", title: "Two" } };
  p.win.rows = [one, two];
  p.win.taskPage(one);
  const reply = p.$("#tpReply");
  reply.value = "a note";
  reply.fire("input");
  p.$("#tpSend").click();
  await p.settle();
"""


def test_a_started_suggestion_does_not_take_over_another_open_task(server):  # noqa: F811
    out = page(server, _SUGGESTION + """
  p.win.taskPage(two);
  p.win.done({ ok: true, id: "new" });
  await p.settle();
  p.win.done({ ok: true });
  await p.settle();
  out.open = p.get("LUM.pageTask");
""")
    assert out["open"] == "s:2"


def test_a_note_that_could_not_start_waits_with_its_own_suggestion(server):  # noqa: F811
    out = page(server, _SUGGESTION + """
  p.win.taskPage(two);
  p.win.done({ ok: false });
  await p.settle();
  out.other = reply.value;
  p.win.taskPage(one);
  out.own = reply.value;
""")
    assert out == {"other": "", "own": "a note"}


def test_file_kinds_and_durations_are_in_the_users_language(server):  # noqa: F811
    out = page(server, """
  out.kind = p.get("FILE_KIND.find(([re]) => re.test('a.exe'))[1]");
  out.times = [5, 65, 3720].map((n) => p.win.fmtDurShort(n));
""", lang="tr")
    assert out == {"kind": "program", "times": ["5sn", "1dk05sn", "1sa02dk"]}
    assert '_("program")' in _src("app.js")


def test_stop_and_a_deleted_chat_keep_the_pasted_mark(tmp_path):
    code = _box(("ui.js", "queueBack"), ("app.js", "leaveChat"), ("app.js", "takeDraft"), ("app.js", "leaveDeleted"), ("ui.js", "flushQueue"))
    out = _run(tmp_path, code + """
let LEFT = "";
const newChat = async () => { leaveChat(); S.status.session = "b"; return true; };
""", """
S.queue = [{ text: "pasted words", pasted: ["pasted words"] }];
queueBack(); calls.push(["stop", S.pasted]);
input.value = ""; S.pasted = []; S.queue = [{ text: "other words", pasted: ["other words"] }];
await leaveDeleted("a"); calls.push(["deleted", S.pasted]);
""")
    assert ["stop", ["pasted words"]] in out and ["deleted", ["other words"]] in out


def test_an_edited_message_that_could_not_be_sent_is_back_in_the_box(tmp_path):
    code = _box(("app.js", "resendFrom"), ("ui.js", "pastedIn"), ("ui.js", "submit"), ("ui.js", "sendMessage"))
    out = _run(tmp_path, code.replace("const api =", "const unused =") + """
const api = async (path, d) => {
  if (path === "/api/rewind") return { ok: true, history: [], pasted: ["words", "gone since"] };
  calls.push(["pasted", d.pasted]); return { ok: false, error: "no" };
};
const hidePopup = () => {}, renderHistory = () => {}, applyStatus = () => {}, refreshChanges = () => {};
const runCommand = async () => false;
""", """
await resendFrom(1, "edited words");
calls.push(["box", input.value]);
""")
    assert ["box", "edited words"] in out and ["pasted", ["words"]] in out
