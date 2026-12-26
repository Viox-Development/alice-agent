"""ALICE Live's bar as a page: all of live.js runs, against a server that is told what to answer (tests/live_page.js)."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def page(tmp_path, script: str):
    f = tmp_path / "bar.js"
    head = (HERE / "live_page.js").read_text(encoding="utf-8").replace("__dirname", json.dumps(str(HERE)))
    f.write_text(head + "\n(async () => {\nawait wait(50);\n" + script + "\n})();", encoding="utf-8")
    res = subprocess.run(["node", str(f)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


JOB = """send({ type: "user" }); send({ type: "busy", value: true }); state.busy = true;
  send({ type: "tool_start", id: "t1", name: "reflex", summary: "Opening Mail" });
  const finish = (text) => { send({ type: "stream_start" }); send({ type: "delta", text }); send({ type: "stream_end", text }); state.busy = false; send({ type: "busy", value: false }); };
"""


def test_the_step_is_the_line_and_the_answer_leaves_by_itself(tmp_path):
    got = page(tmp_path, JOB + """
      const working = [line(), card(), $.stop.hidden];
      finish("Mail is open.");
      const done = [line(), card()];
      await wait(3000); const still = card();
      await wait(9000);
      out({ working, done, still, later: [line(), card()] });""")
    assert got == {"working": ["Opening Mail", None, False], "done": ["Done", "Mail is open."], "still": "Mail is open.", "later": ["", None]}


def test_a_short_answer_that_stands_beside_the_pointer_too_leaves_the_bar_sooner(tmp_path):
    got = page(tmp_path, "state.beside = 160; await wait(3100);" + JOB + """
      finish("Mail is open."); await wait(5200); const short = card();
      send({ type: "user" }); finish("A long one. ".repeat(20)); await wait(5200); const long = card();
      send({ type: "user" }); send({ type: "info", level: "err", text: "it broke" }); await wait(5200);
      out([short, long !== null, card()]);""")
    assert got == [None, True, "it broke"]


def test_the_answer_waits_while_it_is_pointed_at(tmp_path):
    assert page(tmp_path, JOB + """finish("Mail is open."); $.card.matches = () => true; await wait(60000);
      const kept = card(); $.card.matches = () => false; await wait(4000); out([kept, card()]);""") == ["Mail is open.", None]


def test_nothing_of_an_old_error_is_left_in_a_new_job(tmp_path):
    got = page(tmp_path, JOB + """
      send({ type: "info", level: "err", text: "model x failed, trying the next" });
      const error = card();
      send({ type: "stream_start" }); send({ type: "delta", text: "First words" }); send({ type: "stream_end", text: "First words" });
      send({ type: "stream_start" }); send({ type: "delta", text: "The answer" });
      const answer = card();
      send({ type: "info", level: "err", text: "it broke" }); state.busy = false; send({ type: "busy", value: false });
      const failed = [line(), card()];
      send({ type: "user" });
      out({ error, answer, failed, next: [line(), card()] });""")
    assert got == {"error": "model x failed, trying the next", "answer": "First words The answer", "failed": ["Something went wrong", "it broke"], "next": ["Thinking…", None]}


def test_an_error_shows_even_after_the_card_was_put_away(tmp_path):
    assert page(tmp_path, JOB + """send({ type: "delta", text: "a" }); $.cardHide.click(); const away = card();
      state.busy = false; send({ type: "busy", value: false }); $.mic.click(); await wait(50); out([away, card()]);""") == [
        None, "ALICE may not use the microphone. Windows: Settings > Privacy & security > Microphone"]


@pytest.mark.parametrize("summary, said", [
    ('{"goal": "open the settings", "target": "desktop"}', "Open the settings"), ('reflex {"request": "scroll down"}', "Scroll down"),
    ('look {"x": 3}', "Look"), ("Clicked [Send]", "Clicked [Send]"), ("", "Ui act")])
def test_a_step_is_words_never_the_tools_arguments(tmp_path, summary, said):
    assert page(tmp_path, f"""send({{ type: "busy", value: true }});
      send({{ type: "tool_start", id: "t", name: "ui_act", summary: {json.dumps(summary)} }}); out(line());""") == said


def test_a_question_asked_before_the_bar_opened_is_shown_and_can_be_answered(tmp_path):
    got = page(tmp_path, """
      state.busy = true; state.pending = [{ type: "permission", id: "p1", name: "safety_gate", pill: true, summary: "Delete 3 files", seconds: 6.2 }];
      await wait(3100);
      const asked1 = [$.ask.hidden, $.askText.textContent, $.askLeft.textContent, line()];
      $.askYes.click(); await settle();
      send({ type: "permission_done", id: "p1", answer: "y" });
      await wait(1100);  // a state read just before still has it
      out({ asked1, sent: posts.filter((p) => p[0] === "/api/permission"), after: $.ask.hidden });""")
    assert got == {"asked1": [False, "Delete 3 files", "7", "Waiting for you"], "sent": [["/api/permission", {"id": "p1", "answer": "y"}]], "after": True}


def test_a_question_comes_before_what_was_open_in_the_card(tmp_path):
    assert page(tmp_path, JOB + """L.privacy = { models: [], speech: [], permissions: [] }; L.privacyOpen = true; win.LIVE.draw();
      send({ type: "permission", id: "p", name: "safety_gate", pill: true, summary: "Send the mail", seconds: 10 });
      out([$.privacy.hidden, $.ask.hidden, $.cardHead.hidden]);""") == [True, False, True]  # it is answered, not put away


def test_when_alice_is_gone_the_bar_says_so_and_can_be_closed(tmp_path):
    got = page(tmp_path, JOB + """
      down = true; await wait(1500); const early = line();
      await wait(3000);
      const gone = [line(), $.stop.hidden]; key("keydown", { key: "Escape" }); const closed = asked.some((a) => a[0] === "hide");
      down = false; state.busy = false; await wait(3100);
      out({ early, gone, closed, back: line() });""")
    assert got == {"early": "Opening Mail", "gone": ["ALICE isn't running. Close this bar and open it again", True], "closed": True, "back": ""}


def test_words_that_could_not_be_sent_wait_in_the_field(tmp_path):
    assert page(tmp_path, """reply = () => ({ ok: false, error: "no model" }); ctx.words = "open my mail";
      vm.runInContext('send(words, "", { via: "voice" })', ctx); await settle();
      out([$.q.value, card()]);""") == ["open my mail", "no model"]


def test_a_switch_that_did_not_turn_says_so(tmp_path):
    got = page(tmp_path, """reply = () => ({ ok: false, error: "read only" });
      $.mode.click();
      const sw = $.menu.children.flatMap((c) => c.children).filter((c) => c.attrs.role === "switch");
      const names = sw.map((s) => [s.attrs["aria-label"], s.attrs["aria-checked"]]);
      sw[0].click(); await settle(); sw[1].click(); await settle();
      out({ names, sent: posts, card: card() });""")
    assert got == {"names": [["Gemini Live", "true"], ["Ask before each step", "false"]],
                   "sent": [["/api/live/engine", {"on": False}], ["/api/live/confirm", {"on": True}]], "card": "That couldn't be changed: read only"}


def test_a_key_let_go_in_another_window_ends_the_recording(tmp_path):
    got = page(tmp_path, """
      vm.runInContext("startRec = () => { calls.push('start'); }; ", Object.assign(ctx, { calls: [] }));
      const on = { ctrlKey: true, code: "Space", key: " " };
      key("keydown", on); win.fire("blur"); key("keydown", on);
      out(ctx.calls);""")
    assert got == ["start", "start"]  # the second hold counts again


def test_the_shortcut_brings_the_keyboard_to_an_open_bar(tmp_path):
    assert page(tmp_path, """asked.length = 0; send({ type: "live", focus: true }); out([asked.some((a) => a[0] === "focus"), doc.activeElement === $.q]);""") == [True, True]


def test_the_bar_is_left_out_of_pictures_only_while_alice_works(tmp_path):
    assert page(tmp_path, "asked.length = 0;" + JOB + """finish("Mail is open."); out(asked.filter((a) => a[0] === "unseen"));""") == [
        ["unseen", True], ["unseen", False]]


def test_one_place_says_what_alice_has_to_say(tmp_path):
    """For whatever else shows it: a pointer of her own on the screen."""
    got = page(tmp_path, JOB + """const during = win.LIVE.said(); finish("Mail is open."); out([during, win.LIVE.said()]);""")
    assert got == [{"phase": "acting", "line": "Opening Mail", "answer": "", "failed": False},
                   {"phase": "done", "line": "Done", "answer": "Mail is open.", "failed": False}]


WINDOW = """
  // a window that is see-through, and tells what was asked of it with how tall it was and what the page held open then
  const did = [];
  windowSays.shape = () => "soft";
  windowSays.side = () => side;
  let side = "up";
  windowSays.fit = async (need) => { did.push(["window", need, $.top.style.height || ""]); win.innerHeight = need; return need; };
  $.top.animate = (frames, how) => { did.push(["slide", ...frames.map((f) => f.height)]);
    let stop; const finished = new Promise((ok, no) => { stop = no; later(ok, how.duration); });
    return { finished, cancel: () => stop(new Error("cancelled")) }; };
  $.menu.scrollHeight = 518; $.card.scrollHeight = 100;
  win.LIVE.draw(); win.fire("resize"); await wait(50); did.length = 0;
"""


def test_the_menu_grows_out_of_the_bar_and_goes_back_into_it(tmp_path):
    """The window is as tall as it will be before anything moves, and shrinks when the bar is alone again."""
    got = page(tmp_path, WINDOW + """
      $.mode.click(); await wait(100); const half = did.slice(); await wait(300);
      const open = [$.shell.dataset.open, $.top.style.height]; did.length = 0;
      const shown = () => [$.menu.hidden, $.top.children.filter((n) => n.tagName === "div" && !n.hidden && n.inert).length];
      $.mode.click(); await wait(100); const closing = did.slice(), leaves = [shown()]; await wait(300); leaves.push(shown());
      out({ half, open, closing, closed: did, leaves, end: [$.shell.dataset.open, $.top.style.height, win.innerHeight] });""")
    assert got == {"half": [["window", 592, "0px"], ["slide", "0px", "518px"]], "open": ["true", ""],
                   "closing": [["slide", "518px", "0px"]], "closed": [["slide", "518px", "0px"], ["window", 72, ""]],
                   "leaves": [[True, 1], [True, 0]],  # a copy of it is seen until it is back in the bar
                   "end": ["false", "", 72]}


def test_closed_while_it_still_opens_it_goes_back_from_where_it_is(tmp_path):
    got = page(tmp_path, WINDOW + """
      $.mode.click(); await wait(100); $.top.style.height = "200px"; $.mode.click(); await wait(500);
      out([did, win.innerHeight, $.top.style.height]);""")
    assert got == [[["window", 592, "0px"], ["slide", "0px", "518px"], ["slide", "200px", "0px"], ["window", 72, ""]], 72, ""]


def test_what_opens_below_a_bar_at_the_top_is_laid_out_there_before_the_window_grows(tmp_path):
    got = page(tmp_path, WINDOW + """
      side = "down"; const at = []; const fit = windowSays.fit;
      windowSays.fit = (n) => { at.push($.live.dataset.down); return fit(n); };
      $.mode.click(); await wait(400); out([at, $.live.dataset.down]);""")
    assert got == [["true"], "true"]


def test_a_window_that_is_cut_to_shape_shows_it_at_once(tmp_path):
    got = page(tmp_path, WINDOW.replace('() => "soft"', "(r) => { did.push(['cut', r.length]); return true; }") + """
      $.mode.click(); await wait(400); out(did);""")
    assert got[0] == ["window", 592, ""] and ["cut", 1] in got and not [d for d in got if d[0] == "slide"]


def test_the_bar_is_dark_on_every_desktop():
    html = (HERE.parent / "alice" / "app" / "static" / "live.html").read_text(encoding="utf-8")
    assert '<html lang="{{LANG}}" data-theme="dark">' in html  # mode.js gives it the dark colours


def test_what_alice_answers_while_she_works_is_shown(tmp_path):
    """#1714: a word said during a job is answered at once with a `reply`, and the bar dropped it."""
    got = page(tmp_path, JOB + """
      $.cardHide.click(); send({ type: "user" }); send({ type: "reply", text: "Two more steps." });
      const during = [line(), card()];
      send({ type: "tool_end", id: "t", text: "ok" }); await wait(60000); const waits = card();
      finish("Mail is open.");
      out({ during, waits, done: [line(), card()] });""")
    assert got == {"during": ["Thinking…", "Two more steps."], "waits": "Two more steps.", "done": ["Done", "Mail is open."]}


def test_a_failed_request_is_not_done_and_its_reason_waits_to_be_read(tmp_path):
    got = page(tmp_path, JOB + """
      send({ type: "stream_start" }); send({ type: "delta", text: "No model could answer." });
      send({ type: "stream_end", text: "No model could answer.", failed: true });
      state.busy = false; send({ type: "busy", value: false });
      const failed = [line(), card(), win.LIVE.said().failed];
      await wait(600000); const later = [line(), card()];
      send({ type: "user" }); finish("Mail is open."); const next = [line(), card()]; await wait(60000);
      send({ type: "user" }); send({ type: "stream_end", text: "Again.", failed: true }); state.busy = false; send({ type: "busy", value: false });
      $.cardHide.click();
      out({ failed, later, next, left: card() });""")
    assert got == {"failed": ["Something went wrong", "No model could answer.", True], "later": ["Something went wrong", "No model could answer."],
                   "next": ["Done", "Mail is open."], "left": None}


FILES = """
  Object.assign(ctx, { FileReader: class { readAsDataURL() { this.result = "data:;base64,QQ=="; setImmediate(() => this.onload()); } } });
  let n = 0, hold = false;
  const file = (name, size = 10, type = "") => ({ name, size, type, slice: () => ({}), text: async () => "selam" });
  const drop = (...files) => doc.fire("drop", { dataTransfer: { types: ["Files"], files } });
  reply = (p, b) => (p === "/api/upload" ? (hold && b.id ? { ok: false, error: "no" } : { ok: true, id: b.id || "id" + ++n, got: b.id ? 2000000 : hold ? 1500000 : 10, done: Boolean(b.id) || !hold })
    : { ok: true, error: null });
  const names = () => ($.files.hidden ? null : $.files.children.map((c) => c.title));
  const sends = () => posts.filter((p) => p[0] === "/api/send").map((p) => p[1]);
"""


def test_files_dropped_or_pasted_go_with_the_next_message(tmp_path):
    """#1726: dropping a PDF on the bar did nothing."""
    got = page(tmp_path, FILES + """
      doc.fire("dragenter", { dataTransfer: { types: ["Files"] } }); const over = [line(), $.shell.dataset.drop];
      drop(file("teklif.pdf", 10, "application/pdf"), file("not.txt")); await wait(50);
      const dropped = [names(), $.card.hidden, line(), $.shell.dataset.drop];
      doc.fire("paste", { clipboardData: { files: [file("ses.mp3")] } }); await wait(50);
      $.files.children[2].children[2].click(); await wait(50);  // taken back
      $.q.value = "özetle"; $.q.fire("keydown", { key: "Enter" }); await wait(50);
      const first = sends();
      drop(file("a.zip")); await wait(50); $.q.fire("keydown", { key: "Enter" }); await wait(50);  // no words: the file is the message
      out({ over, dropped, first, after: names(), second: sends()[1], forgot: posts.filter((p) => p[1].cancel).map((p) => p[1].id) });""")
    assert got["over"] == ["Let go to attach", "true"]
    assert got["dropped"] == [["teklif.pdf", "not.txt"], False, "", "false"]
    assert got["first"] == [{"text": "özetle", "sid": "alice-live", "files": [{"id": "id1", "name": "teklif.pdf"}, {"name": "not.txt", "text": "selam"}]}]
    assert got["after"] is None and got["forgot"] == ["id2"]
    assert got["second"] == {"text": "", "sid": "alice-live", "files": [{"id": "id3", "name": "a.zip"}]}


def test_a_message_waits_for_its_files_and_does_not_go_without_them(tmp_path):
    got = page(tmp_path, FILES + """
      let done = null; const plain = reply;
      reply = (p, b) => (p === "/api/upload" ? new Promise((r) => { done = r; }) : plain(p, b));
      drop(file("a.pdf")); await wait(50); $.q.value = "özetle"; $.q.fire("keydown", { key: "Enter" }); await wait(50);
      const waits = [sends().length, line()]; done({ ok: true, id: "x", got: 10, done: true }); await wait(50);
      const went = [sends().length, line(), $.q.value];
      drop(file("b.pdf")); await wait(50); $.q.value = "bunu da"; $.q.fire("keydown", { key: "Enter" }); await wait(50);
      done({ ok: false, error: "disk full" }); await wait(50);
      out({ waits, went, failed: [sends().length, card(), $.q.value, names()] });""")
    assert got == {"waits": [0, "Sending once the files are uploaded"], "went": [1, "", ""],
                   "failed": [1, "disk full", "bunu da", None]}


def test_with_the_microphone_open_files_go_to_the_live_model_and_stay_until_they_are_used(tmp_path):
    got = page(tmp_path, FILES + """
      const given = () => posts.filter((p) => p[0] === "/api/live/voice/files").map((p) => p[1]);
      vm.runInContext(`one = { open: true, out: { id: "e1" } }`, ctx);
      drop(file("a.pdf")); await wait(50); drop(file("b.pdf")); await wait(50);
      const two = given(); $.files.children[0].children[2].click(); await wait(50);
      const one = given().slice(two.length); drop(file("c.bin", 5e9)); await wait(50);
      send({ type: "live_files" }); await wait(50);
      out({ two, one, after: names(), said: card() });""")
    assert got["two"][-1] == {"id": "e1", "files": [{"id": "id1", "name": "a.pdf"}, {"id": "id2", "name": "b.pdf"}], "images": []}
    assert got["one"] == [{"id": "e1", "files": [{"id": "id2", "name": "b.pdf"}], "images": []}]
    assert got["after"] is None and "too large" in got["said"]


TALK = """const rows = () => [$.you.textContent, $.reply.textContent];
      const says = (...t) => { send({ type: "stream_start" }); for (const x of t) send({ type: "delta", text: x }); };
      const over = async () => { state.busy = false; send({ type: "busy", value: false }); await wait(50); };
      const asks = (t) => { state.busy = true; send({ type: "user", text: t }); send({ type: "busy", value: true }); };
"""


def test_a_sentence_goes_on_over_the_steps_and_stands_under_what_it_answers(tmp_path):
    got = page(tmp_path, TALK + """
      asks("2048 oyna"); says("Dizilim fena değil. Aşağı ve sağa ");
      send({ type: "tool_start", id: "t1", name: "hands", summary: "key down" }); send({ type: "tool_end", id: "t1", name: "hands" });
      says("yaparak taşları ", "köşeye sıkıştıralım."); send({ type: "stream_end", text: "yaparak taşları köşeye sıkıştıralım." }); await wait(50);
      out(rows());""")
    assert got == ["2048 oyna", "Dizilim fena değil. Aşağı ve sağa yaparak taşları köşeye sıkıştıralım."]


def test_only_what_is_said_now_stands_in_the_card(tmp_path):
    """What was said before is in ALICE's own window."""
    got = page(tmp_path, TALK + """
      for (const [a, b] of [["bir", "Bir."], ["iki", "İki."]]) { asks(a); says(b); await over(); }
      const two = rows(); asks("üç"); const waits = $.says.hidden; says("Üç."); await wait(50); out([two, waits, rows()]);""")
    assert got == [["iki", "İki."], True, ["üç", "Üç."]]


def test_what_is_said_while_she_works_takes_the_place_of_what_was_said_before(tmp_path):
    got = page(tmp_path, TALK + """
      asks("listeyi temizle"); says("Başlıyorum."); send({ type: "user", text: "ilk satır kalsın", steer: true });
      send({ type: "user", text: "ilk satır kalsın", steer: true });  // told twice, by the ear and by the chat
      says("Tamam, ilki kalıyor."); await wait(50); out(rows());""")
    assert got == ["ilk satır kalsın", "Tamam, ilki kalıyor."]


def test_a_turn_she_begins_herself_has_no_words_of_the_user(tmp_path):
    got = page(tmp_path, TALK + """
      asks("bir"); says("Bir."); await over(); state.busy = true; send({ type: "report", kind: "system_note", text: "x" }); send({ type: "busy", value: true });
      says("Devam ediyorum."); await wait(50); out(rows());""")
    assert got == ["", "Devam ediyorum."]


# ------------------------------------------------------------------ what went wrong before the bar was drawn anew
ASK = 'send({ type: "permission", id: "p", name: "safety_gate", pill: true, summary: "Send the mail", seconds: 10 });'


def test_a_question_is_never_behind_a_menu(tmp_path):
    assert page(tmp_path, JOB + "$.mode.click(); const open = !$.menu.hidden; " + ASK
                + " out([open, $.menu.hidden, $.card.hidden, $.ask.hidden]);") == [True, True, False, False]


def test_stopped_by_the_user_is_not_done(tmp_path):
    got = page(tmp_path, JOB + """$.stop.click(); await settle(); state.busy = false; send({ type: "busy", value: false });
      const stopped = [line(), $.live.dataset.phase]; await wait(20000); const later = line();
      send({ type: "user" }); finish("Mail is open."); out([stopped, later, line()]);""")
    assert got == [["Stopped", "stopped"], "", "Done"]


def test_a_button_is_not_replaced_while_it_is_pressed(tmp_path):
    assert page(tmp_path, JOB + """send({ type: "ask_choice", id: "c", question: "Which?", options: ["A", "B"] });
      const a = $.choiceBtns.children[0]; win.LIVE.draw(); const same = a === $.choiceBtns.children[0];
      send({ type: "ask_choice", id: "d", question: "Which?", options: ["A", "C"] });
      out([same, $.choiceBtns.children.map((b) => b.textContent)]);""") == [True, ["A", "C"]]


def test_what_is_typed_stays_when_something_else_is_sent(tmp_path):
    """A spoken request emptied the field; so did an answer that came while the user wrote on."""
    assert page(tmp_path, """$.q.value = "half a sen"; ctx.words = "open my mail"; vm.runInContext('send(words, "", { via: "voice" })', ctx); await settle();
      const spoken = $.q.value; $.q.fire("keydown", { key: "Enter" }); $.q.value = "half a sentence more"; await settle(); const more = $.q.value;
      $.q.fire("keydown", { key: "Enter" }); await settle(); out([spoken, more, $.q.value]);""") == ["half a sen", "half a sentence more", ""]


def test_enter_twice_sends_once(tmp_path):
    assert page(tmp_path, """$.q.value = "open my mail"; $.q.fire("keydown", { key: "Enter" }); $.q.fire("keydown", { key: "Enter" }); await settle();
      out(posts.filter((p) => p[0] === "/api/send").length);""") == 1


def test_that_the_user_has_the_mouse_can_be_put_away(tmp_path):
    got = page(tmp_path, JOB + """state.taken = true; state.busy = false; await wait(1100); const shown = [$.card.hidden, $.taken.hidden, line()];
      $.cardHide.click(); await wait(9000); out([shown, [$.card.hidden, line()]]);""")
    assert got == [[False, False, "Stopped"], [True, ""]]


def test_a_plan_shows_although_the_card_was_put_away_and_comes_back_when_it_could_not_be_sent(tmp_path):
    got = page(tmp_path, JOB + """send({ type: "stream_start" }); send({ type: "delta", text: "First" }); $.cardHide.click(); const away = $.card.hidden;
      send({ type: "tool_end", id: "t1", name: "reflex", card: { kind: "next_step", recap: "Preview:\\n1. Open Mail", options: ["Run live", "Cancel"] } });
      state.busy = false; send({ type: "busy", value: false }); const plan = [$.card.hidden, $.plan.hidden];
      reply = () => ({ ok: false, error: "no model" }); $.planYes.click(); await settle();
      out({ away, plan, failed: [$.plan.hidden, $.steps.children.length, $.q.value, card()] });""")
    assert got == {"away": True, "plan": [False, False], "failed": [False, 1, "", "no model"]}


def test_esc_closes_what_is_open_before_the_bar(tmp_path):
    got = page(tmp_path, """const esc = () => { key("keydown", { key: "Escape" }); return asked.some((a) => a[0] === "hide"); };
      L.commands = []; win.LIVE.draw(); const panel = [esc(), $.card.hidden];
      $.q.value = "half a sentence"; const written = [esc(), line()]; const again = esc(); out([panel, written, again]);""")
    assert got == [[False, True], [False, "Esc again closes ALICE Live"], True]


def test_a_question_nobody_answered_says_it_was_not_done(tmp_path):
    assert page(tmp_path, JOB + ASK + 'send({ type: "permission_done", id: "p", pill: "timeout" }); out([$.card.hidden, line()]);') == [
        True, "Nobody answered in time, so it wasn't done"]


def test_a_question_that_is_over_leaves_although_its_end_was_not_heard(tmp_path):
    assert page(tmp_path, JOB + "state.pending = [{ id: 'p', type: 'permission' }]; await wait(100); " + ASK
                + " await wait(1500); const waits = $.ask.hidden; state.pending = []; await wait(3000); out([waits, $.ask.hidden, line()]);") == [
        False, True, "Opening Mail"]
