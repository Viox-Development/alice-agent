/* The phone page's own scripts against the account server that run.py started: opens every page and part of the phone's page
   as a person would, and lists what the server refused and what the page said about it. No browser: tests/page_dom.js stands in.

     python scripts/web_app/run.py > /tmp/run.json &   # wait for its first line
     node scripts/web_app/phone.js /tmp/run.json

   Ends with an error when a script failed or the server answered something that isn't a refusal with its reason. */
const fs = require("fs"), http = require("http"), path = require("path");
const { phone, PC_ONLY } = require(path.join(__dirname, "..", "..", "tests", "phone_page.js"));
const about = JSON.parse(fs.readFileSync(process.argv[2], "utf8").split("\n")[0]);
const site = new URL(about.url), cookie = about.cookie.name + "=" + about.cookie.value;
const bad = [], refused = new Map(), errors = [];

function headersOf(method, o) {
  const own = method === "POST" ? { Origin: site.origin } : {};
  return { Cookie: cookie, "Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "empty", ...own, ...Object.fromEntries(new Headers(o.headers || {})) };
}

function ask(url, init) {
  const o = init || {}, u = new URL(url, site), method = (o.method || "GET").toUpperCase();
  return new Promise((ok, no) => {
    const r = http.request(u, { method, headers: headersOf(method, o) }, (a) => {
      if (o.stream) { o.stream(a); return; }
      const parts = [];
      a.on("data", (d) => parts.push(d));
      a.on("end", () => {
        const raw = Buffer.concat(parts), name = method + " " + u.pathname;
        if (a.statusCode >= 400) {
          let j = {};
          try { j = JSON.parse(raw); } catch (e) { /* not JSON */ }
          refused.set(name, a.statusCode + " " + (j.code || "") + " " + (j.error || ""));
          if (a.statusCode >= 500 || !(j.error || j.code)) bad.push(name + ": " + a.statusCode + " " + raw.toString().slice(0, 120));
        }
        const kept = Object.entries(a.headers).filter((x) => typeof x[1] === "string");
        ok(new Response(a.statusCode === 304 ? null : raw, { status: a.statusCode, headers: Object.fromEntries(kept) }));
      });
    });
    r.on("error", no);
    r.end(o.body);
  });
}

class Events {
  constructor(u) {
    this.readyState = 0;
    ask(u, { stream: (a) => {
      this.readyState = 1;
      if (this.onopen) this.onopen();
      let text = "";
      a.on("data", (d) => {
        text += d;
        const all = text.split("\n\n");
        text = all.pop();
        for (const e of all) if (e.startsWith("data: ") && this.onmessage) this.onmessage({ data: e.slice(6) });
      });
      a.on("end", () => { this.readyState = 2; });
    } }).catch(() => {});
  }
  close() { this.readyState = 2; }
  static get OPEN() { return 1; }
  static get CLOSED() { return 2; }
}

const short = (e) => String((e && e.stack) || e).split("\n").slice(0, 3).join(" ");

async function main() {
  const html = await (await ask("/m")).text();
  const token = /<meta content="([0-9a-f]{64})" name="alice-token"/.exec(html)[1];
  const who = /name="alice-account" content="([^"]+)" data-own="(\d)"/.exec(html);
  const asked = [];
  process.on("unhandledRejection", (e) => errors.push(short(e)));
  process.on("uncaughtException", (e) => errors.push(short(e)));
  const p = await phone({ token, account: who[1], own: who[2] === "1", fetch: (u, i) => { asked.push(String(u)); return ask(u, i); }, more: { EventSource: Events } });
  // real answers take real time: both clocks go on together
  const calm = async (n) => { for (let i = 0; i < (n || 12); i++) { await new Promise((r) => setTimeout(r, 25)); await p.wait(50); } };
  const words = (s) => p.$$(s).map((n) => n.textContent.replace(/\s+/g, " ").trim()).filter(Boolean);
  const look = async (name, code, from) => {
    const before = errors.length;
    try { p.eval(code); } catch (e) { errors.push(name + ": " + short(e)); }
    await calm();
    const at = "#v-" + p.eval("S.tab"), over = words(at + " .page").slice(-1);
    const said = from ? words(from) : over.length ? over : words(at);
    console.log((errors.length > before ? "BAD " : "ok  ") + name.padEnd(26) + " " + (said.join(" ") || "(nothing)").slice(0, 150));
    if (!said.length) bad.push(name + ": nothing on the page");
  };
  const page = (tab, call) => 'show("' + tab + '"); popAll("' + tab + '"); ' + call;

  await calm(40);
  await look("ALICE", "1");
  p.$("#q").value = "The date test fails. Can you fix it?";
  await look("a message", "send()");
  await calm(200);
  console.log("    " + words("#msgs article").slice(-1)[0].slice(0, 120));
  for (const t of ["bell", "proj", "pc", "mem", "more"]) await look(t, 'show("' + t + '")');
  for (const k of ["suggested", "scheduled", "pending"]) await look("Focus, " + k, 'show("bell"); DM.tasksTab = "' + k + '"; renderBell()');
  await look("Computer, its part", 'show("pc"); dmPcPick("pc")');
  for (const f of ["dmwChatPage", "dmwChangesPage", "dmwContextPage", "dmwBrowserPage", "dmwPrsPage", "dmwAgentsPage"]) {
    await look(f, page("pc", f + "(); STACK.pc[STACK.pc.length - 1].refresh()"));
  }
  for (const f of ["openAutomations", "openNotes", "openHealth", "openSettings", "openWebAccount"]) await look(f, page("more", f + "()"));
  for (const k of p.eval("SETTINGS_TABS.map((t) => t[0])")) await look("Settings, " + k, page("more", 'sxPhoneOpen("' + k + '")'));
  await look("the account's sheet", "dmAccount()", "#sheet");
  await look("the chats", "historySheet()", "#sheet");

  const pc = [...new Set(asked.filter((u) => PC_ONLY.some((x) => u.startsWith(x))))];
  console.log("asked of a computer: " + (pc.join(", ") || "nothing"));
  console.log("refused:\n    " + ([...refused].map((x) => x.join(": ")).join("\n    ") || "nothing"));
  if (errors.length) console.log("errors:\n    " + [...new Set(errors)].join("\n    "));
  if (bad.length) console.log("bad:\n    " + [...new Set(bad)].join("\n    "));
  process.exit(errors.length || bad.length ? 1 : 0);
}
main();
