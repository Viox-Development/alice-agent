"use strict";
/* ALICE quick bar: type or say a question, the answer streams below. */

const TOKEN = document.querySelector('meta[name="alice-token"]').content;
// Link to Projects: the full app is on the same server.
document.getElementById("projLink").href = "/?t=" + encodeURIComponent(TOKEN) + "#projects";
const $ = (s) => document.querySelector(s);
const q = $("#q"), out = $("#out"), statusEl = $("#status"), mic = $("#mic");
let image = null;   // base64 PNG
let files = [];     // other attached files (attach.js)
let waiting = false;
let cur = null;     // akan cevap: {el, text}
let busy = false;
let sending = false;  // a message is on its way: a second Enter doesn't send it again
let session = "";   // the chat in front: the event stream carries events of every chat (background ones, the phone)

async function api(path, body) {
  const opts = { headers: { "X-Alice-Token": TOKEN } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  try {
    return await (await fetch(path, opts)).json();
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = text;
  return e;
}

const md = mdHtml;  // md.js
const show = () => { out.hidden = false; out.scrollTop = out.scrollHeight; };
const setStatus = (t) => { statusEl.textContent = t || ""; };

function autosize() {
  q.style.height = "auto";
  q.style.height = Math.min(q.scrollHeight, 120) + "px";
}

function setImage(b64) {
  image = b64;
  $("#attach").hidden = !b64;
  if (b64) $("#attach img").src = "data:image/png;base64," + b64;
}

function drawFiles() {
  const box = $("#files");
  box.replaceChildren(...files.map((f) => attachChip(f, () => dropFile(f))));
  box.hidden = !files.length;
}
function dropFile(f) { files = files.filter((x) => x !== f); drawFiles(); }
function addFiles(list) {
  return attachFiles(list, {
    image: (f, other) => {
      const fr = new FileReader();
      fr.onload = () => {
        const im = new Image();
        im.onload = () => setImage(String(fr.result).split(",")[1]);
        im.onerror = other;
        im.src = fr.result;
      };
      fr.onerror = other;
      fr.readAsDataURL(f);
    },
    add: (f) => { files.push(f); drawFiles(); }, drop: dropFile, fail: addErr,
  }, { files: files.length, images: ATTACH_IMAGES_MAX - 1 });  // one picture has a place here; more go as files
}

const PAGE_COMMANDS = ["help", "new", "compact", "mode", "plan", "model", "think", "rewind", "usage", "cwd",
  "tools", "mcp", "memory"];
// Spoken words that can't be sent now go into the box, behind what is typed there.
function keepSaid(text) {
  if (!text || q.value.includes(text)) return;
  q.value = (q.value.trim() ? q.value.trim() + " " : "") + text;
  autosize();
}
async function send(said) {
  const text = (said ?? q.value).trim(), typed = q.value;
  if (!text && !image && !files.length) return;
  if (waiting || sending) return keepSaid(text);
  if (busy) { keepSaid(text); setStatus(_("the previous job is still running (Esc stops it)")); return; }
  // The ALICE window's own commands (/clear, /mode...) work there; sent from here they came back "unknown command".
  const cmd = (text.match(/^\/([\w-]+)/) || [])[1];
  if (cmd && cmd.toLowerCase() === "clear") {  // the chat in front is emptied in place, as /clear does in the window
    const r = await api("/api/clear", {});
    if (!r || !r.ok) { addErr((r && r.error) || _("Could not clear the conversation")); return; }
    out.innerHTML = ""; out.hidden = true;
    q.value = ""; autosize();
    return;
  }
  if (cmd && PAGE_COMMANDS.includes(cmd.toLowerCase())) {
    addErr(_("/{name} works in the ALICE window", { name: cmd.toLowerCase() }));
    return;
  }
  if (files.length && attachBusy(files)) {
    waiting = true;
    setStatus(_("Sending once the files are uploaded"));
    const all = await attachSettled(files);
    waiting = false;
    setStatus("");
    if (!all || attachBusy(files)) return;
  }
  sending = true;
  // The message goes to the chat in front; it may have changed on the desktop (not every change arrives as an event).
  const st = await api("/api/state");
  if (st && st.session) session = st.session;
  const sent = files;
  const r = await api("/api/send", { text: text || (sent.length ? "" : _("What is in this screenshot? If there is an error, explain it and say how to fix it.")),
                                     images: image ? [image] : [], files: sent.length ? attachPayload(sent) : [] });
  sending = false;
  if (!r.ok) { keepSaid(text); addErr(r.error || _("could not send")); return; }
  if (said === undefined && q.value === typed) q.value = "";  // what is typed isn't lost to a spoken message
  setImage(null);
  if (sent.length) { files = files.filter((f) => !sent.includes(f)); drawFiles(); }
  autosize();
}

// The window's commands taken from Claude Code's list, and their other names: they say where they work too.
PAGE_COMMANDS.push("copy", "export", "rename", "resume", "sessions", "status", "context", "diff", "recap", "stop",
  "doctor", "free", "config", "settings", "permissions", "tasks", "theme", "update", "cost", "stats", "undo", "checkpoint",
  "effort", "cd");

function addErr(t) { out.appendChild(el("div", "err", t)); show(); }

// A stream that opens again starts with the state: the end of a job, a question and its answer may have been missed.
let cut = false;
let answered = "";  // the last answer shown whole
async function lastAnswer(at) {
  const rows = await api("/api/history?brief=1&sid=" + encodeURIComponent(at));
  if (!Array.isArray(rows) || session !== at || busy) return;
  const last = rows.slice(rows.map((r) => r.type).lastIndexOf("user") + 1).filter((r) => r.type === "assistant" && r.text).pop();
  if (last && last.text !== answered) handlers.stream_end({ text: last.text });
}
function readAgain(st) {
  const missed = busy && !st.busy;  // the answer was finished while nobody listened
  handlers.busy({ value: !!st.busy });
  if (missed) lastAnswer(session);
  for (const n of [...out.querySelectorAll(".perm")]) n.remove();
  for (const p of st.pending || []) if (!p.sid || p.sid === session) handlers[p.type](p);
}

/* ---------------------------------------------------------------- olaylar */
const handlers = {
  status: (ev) => {
    if (ev.session) session = ev.session;
    if (cut) { cut = false; readAgain(ev); }
  },
  user: (ev) => { out.appendChild(el("div", "user", ev.text)); show(); },
  busy: (ev) => { busy = ev.value; setStatus(busy ? _("thinking…") : ""); },
  stream_start: () => { cur = null; },
  delta: (ev) => {
    if (!cur) { cur = { el: el("div", "msg"), text: "" }; out.appendChild(cur.el); }
    cur.text += ev.text;
    cur.el.innerHTML = md(cur.text);
    show();
  },
  stream_reset: () => { if (cur) { cur.el.remove(); cur = null; } },
  stream_end: (ev) => {
    if (!cur && ev.text) { cur = { el: el("div", "msg"), text: ev.text }; out.appendChild(cur.el); }
    if (cur) cur.el.innerHTML = md(answered = ev.text || cur.text);
    cur = null;
    show();
  },
  tool_start: (ev) => { out.appendChild(el("div", "tool", `● ${ev.name} ${ev.summary || ""}`.slice(0, 160))); setStatus(_("{name} running…", { name: ev.name })); show(); },
  tool_end: (ev) => { if (ev.is_error) addErr(`${ev.name}: ${(ev.text || "").slice(0, 200)}`); },
  permission: (ev) => {
    const box = el("div", "perm", _("Permission needed: {name} — {summary}", { name: ev.name, summary: ev.summary }));
    box.id = "perm-" + ev.id;
    // As on the main window: the safety gate takes only Now and Cancel, and a step that sends or deletes is never allowed
    // for good (the server refuses it too).
    const lasting = ev.risk !== "danger" && ev.risk !== "send";
    const answers = ev.pill ? [["y", _("Now")], ["n", _("Cancel")]]
      : [["y", _("Yes")], ["n", _("No")], ["a", _("Always allow in this session")], ...(lasting ? [["p", _("Always in this project")]] : [])];
    for (const [ans, label] of answers) {
      const b = el("button", null, label);
      b.onclick = () => api("/api/permission", { id: ev.id, answer: ans });
      box.appendChild(b);
    }
    out.appendChild(box);
    show();
  },
  permission_done: (ev) => { const b = document.getElementById("perm-" + ev.id); if (b) b.remove(); },
  ask_choice: (ev) => {
    const box = el("div", "perm", ev.question);
    box.id = "perm-" + ev.id;
    for (const o of ev.options || []) {
      const b = el("button", null, String(o).split(" — ")[0]);
      b.onclick = () => api("/api/choice", { id: ev.id, answer: o });
      box.appendChild(b);
    }
    out.appendChild(box);
    show();
  },
  ask_choice_done: (ev) => { const b = document.getElementById("perm-" + ev.id); if (b) b.remove(); },
  info: (ev) => { if (/hata|başarısız|veremedi|error|failed/i.test(ev.text)) addErr(ev.text); },
};

function connect() {
  const es = new EventSource("/api/events?t=" + encodeURIComponent(TOKEN));
  es.onopen = () => { if (statusEl.dataset.offline) { delete statusEl.dataset.offline; setStatus(busy ? _("thinking…") : ""); } };
  es.onerror = () => {
    cut = true;
    statusEl.dataset.offline = "1";
    setStatus(_("lost the connection to ALICE, reconnecting…"));
    if (es.readyState === EventSource.CLOSED) { es.close(); setTimeout(connect, 3000); }
  };
  es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch { return; }
    // Keep the stream, permission cards and "done" events of background chats or the phone out of the quick bar.
    if (ev.sid && session && ev.sid !== session) return;
    if (handlers[ev.type]) handlers[ev.type](ev);
  };
}

/* ---------------------------------------------------------------- mikrofon */
let rec = null, chunks = [], held = false, opening = false;

async function startRec() {
  held = true;
  if (rec || opening) return;
  opening = true;
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (!held) { stream.getTracks().forEach((t) => t.stop()); return; }  // let go while the browser was still asking
    rec = new MediaRecorder(stream);
    chunks = [];
    rec.ondataavailable = (e) => chunks.push(e.data);
    rec.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      const blob = new Blob(chunks, { type: rec.mimeType });
      rec = null;
      mic.classList.remove("rec");
      if (blob.size < 2000) { setStatus(""); return; }
      setStatus(_("transcribing…"));
      const b64 = await new Promise((res) => {
        const fr = new FileReader();
        fr.onload = () => res(String(fr.result).split(",")[1]);
        fr.readAsDataURL(blob);
      });
      const r = await api("/api/transcribe", { audio: b64, mime: blob.type });
      setStatus("");
      if (!r.ok) { addErr(_("not understood: {error}", { error: r.error || "" })); return; }
      if (r.text) send(r.text);
    };
    rec.start();
    mic.classList.add("rec");
    setStatus(_("listening… (sent when you let go)"));
  } catch (e) {
    addErr(_("could not open the microphone: {error}", { error: e }));
  } finally {
    opening = false;
  }
}
const stopRec = () => { held = false; if (rec && rec.state === "recording") rec.stop(); };

mic.addEventListener("pointerdown", (e) => { e.preventDefault(); startRec(); });
mic.addEventListener("pointerup", stopRec);
mic.addEventListener("pointerleave", stopRec);

/* ------------------------------------------------------------------- keys */
q.addEventListener("input", autosize);
q.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); }
});
let spaceHeld = false, leaving = false;
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    if (busy) return api("/api/stop", {});
    if ((q.value.trim() || image || files.length) && !leaving) {  // once more, when something would be lost
      leaving = true;
      setTimeout(() => { leaving = false; }, 3000);
      return setStatus(_("Esc again closes it; what you wrote is lost"));
    }
    window.close();
  } else if (e.ctrlKey && e.key.toLowerCase() === "n") {
    e.preventDefault();
    api("/api/new", {}).then((r) => {
      if (!r || !r.ok) return addErr((r && r.error) || _("Could not open a new chat"));  // the chat shown is still the one in front
      if (r.session) session = r.session;
      out.innerHTML = ""; out.hidden = true;
    });
  } else if (e.ctrlKey && e.code === "Space" && !spaceHeld) {
    e.preventDefault();
    spaceHeld = true;
    startRec();
  }
});
document.addEventListener("keyup", (e) => {
  if (spaceHeld && (e.code === "Space" || e.key === "Control")) { spaceHeld = false; stopRec(); }
});
$("#dropImg").onclick = () => setImage(null);
q.addEventListener("paste", (e) => {
  const list = attachDropped(e.clipboardData, addErr);
  if (!list.length) return;
  e.preventDefault();
  addFiles(list);
});
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => { e.preventDefault(); addFiles(attachDropped(e.dataTransfer, addErr)); });

/* ----------------------------------------------------------------- startup */
(async function boot() {
  connect();
  const p = await api("/api/quick/pending");
  if (p.image) setImage(p.image);
  if (p.text) { q.value = p.text; autosize(); }
  if (p.autosend) send();
  if (p.listen) startRec();
  q.focus();
})();
