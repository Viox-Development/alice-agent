"""android/app/src/main/assets/events.js, run in node: it stands in for EventSource where the app hands the page its
events itself (#1834), so it has to behave as the browser's own does."""

import shutil
import subprocess
from pathlib import Path

import pytest

JS = Path(__file__).parents[1] / "android" / "app" / "src" / "main" / "assets" / "events.js"
pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

WORLD = """
const sent = [], timers = [];
globalThis.window = globalThis;
globalThis.location = { href: "https://pc.alice.invalid/m" };
globalThis.EventSource = class { constructor(url) { this.native = url; } };
globalThis.AliceEvents = { postMessage: (t) => sent.push(JSON.parse(t)) };
globalThis.setTimeout = (f, ms) => { timers.push([f, ms]); return timers.length; };
globalThis.clearTimeout = (n) => { if (timers[n - 1]) timers[n - 1][0] = () => {}; };
const tell = (id, t, d) => AliceEvents.onmessage({ data: JSON.stringify({ id, t, d }) });
const eq = (a, b) => { if (JSON.stringify(a) !== JSON.stringify(b)) throw new Error(JSON.stringify(a) + " is not " + JSON.stringify(b)); };
const follow = (es, got = []) => { es.onopen = () => got.push("open"); es.onerror = () => got.push("error " + es.readyState); es.onmessage = (e) => got.push(e.data); return got; };
"""


def run(script: str) -> None:
    r = subprocess.run(["node", "-e", f"{WORLD}\n{JS.read_text(encoding='utf-8')}\n{script}"], capture_output=True, text=True,
                       encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


def test_an_event_reaches_the_page_as_it_comes_also_in_pieces():
    run(r"""
        const es = new EventSource("/api/events?sid=x"), got = follow(es), id = sent[0].open;
        eq([sent[0].url, es.readyState, EventSource.OPEN], ["https://pc.alice.invalid/api/events?sid=x", 0, 1]);
        tell(id, "open");
        tell(id, "data", "data: one\n\n");
        eq(got, ["open", "one"]);
        tell(id, "data", "da"); tell(id, "data", "ta: t"); tell(id, "data", "wo\r"); tell(id, "data", "\ndata:lines\r\n"); tell(id, "data", "\r\n: ping\n\n");
        eq(got, ["open", "one", "two\nlines"]);
        let beats = 0;                                    // the server's sign of life: the page can tell quiet from dead
        es.addEventListener("beat", () => beats++);
        tell(id, "data", ": ping\n\n"); tell(id, "data", ": ping\n\n");
        eq([beats, got.length], [2, 3]);
        let named = 0;
        es.addEventListener("note", (e) => { named++; eq([e.data, e.lastEventId], ["3", "7"]); });
        tell(id, "data", "event: note\nid: 7\ndata: 3\n\ndata: after\n\n");
        eq([got.at(-1), named], ["after", 1]);
    """)


def test_a_cut_stream_opens_again_and_a_refused_one_is_closed():
    run(r"""
        const es = new EventSource("https://cloud.alice.invalid/api/v1/events?sid=x"), got = follow(es), id = sent[0].open;
        tell(id, "open"); tell(id, "data", "id: 9\nretry: 50\ndata: a\n\ndata: half"); tell(id, "end");
        eq([got, es.readyState, timers[0][1]], [["open", "a", "error 0"], 0, 50]);
        timers[0][0]();
        const again = sent[1];
        eq([sent.length, again.last, again.open !== id], [2, "9", true]);
        tell(id, "data", "data: late\n\n");               // of the stream that is over
        tell(again.open, "open"); tell(again.open, "data", "data: b\n\n");  // the half event is gone, as in a browser
        eq(got.slice(3), ["open", "b"]);
        const no = new EventSource("/api/events"), said = follow(no);
        tell(sent[2].open, "fail");
        eq([said, no.readyState, timers.length], [["error 2"], 2, 1]);
    """)


def test_a_closed_stream_says_nothing_more():
    run(r"""
        const es = new EventSource("/api/events"), got = follow(es), id = sent[0].open;
        es.onmessage = (e) => { got.push(e.data); es.close(); };
        tell(id, "open"); tell(id, "data", "data: a\n\ndata: b\n\n"); tell(id, "data", "data: c\n\n");
        eq([got, es.readyState, sent[1]], [["open", "a"], 2, { close: id }]);
        es.close();
        eq(sent.length, 2);
        const cut = new EventSource("/api/events");
        tell(sent[2].open, "end"); cut.close(); timers[0][0]();
        eq(sent.length, 3);                                 // closed while it waited: not opened again
    """)


def test_other_addresses_keep_the_browsers_own_stream():
    run("""eq([new EventSource("http://192.168.1.5:8600/api/events").native, sent.length], ["http://192.168.1.5:8600/api/events", 0]);""")
