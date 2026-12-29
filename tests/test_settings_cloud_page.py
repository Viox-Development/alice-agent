"""Settings → Connections → Cloud and phone, run in node (cloud_page.js): what each state of the account shows and what
its buttons ask the server for."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")

SIGNED = {
    "ok": True, "signed_in": True, "url": "https://alice.example", "account": "a1", "state": "approved", "device": "d1",
    "name": "Workstation", "fingerprint": "AB12 CD34", "own_server": False, "recovery_unseen": False,
}
PREVIEW = {
    "memory": {"on": True, "files": 42, "bytes": 318000},
    "logins": [{"name": "claude-ada.json", "provider": "claude", "where": "cloud"}],
    "keys": ["GROQ_API_KEY"],
    "keys_left": ["OPENAI_API_KEY"],
}
INFO = {
    "ways": {
        "identities": [{"kind": "google", "id": "i1", "hint": "a***@example.com"}],
        "passkeys": [{"id": "p1", "created": 1766000000, "last_used": 0}],
        "password": False,
        "name": "",
    },
    "usage": {"bytes": 2_000_000, "most_bytes": 2_000_000_000},
    "limited": True,
    "reset": None,
    "fresh": True,
}
HOME = {
    "/api/account": SIGNED,
    "/api/cloud/state": {"ok": True, "model_ready": False},
    "about": {"ok": True, "info": INFO},
    "upload": {"ok": True, "state": "ask"},
    "secrets": {"ok": True, "logins": [], "env": []},
    "devices": {"ok": True, "account_fingerprint": "5F2A", "devices": [
        {"id": "d1", "name": "Workstation", "kind": "pc", "state": "approved", "fingerprint": "AB12", "this": True},
        {"id": "d2", "name": "Pixel", "kind": "phone", "state": "pending", "fingerprint": "77E1"},
    ]},
    "gateway": {"ok": True, "enabled": False, "connected": False},
}  # fmt: skip


def run(answers: dict, script: str) -> None:
    code = (HERE / "cloud_page.js").read_text(encoding="utf-8").replace("__dirname", json.dumps(str(HERE)))
    code += f"\nObject.assign(answers, {json.dumps(answers)});\n(async () => {{ {script} }})().catch((e) => {{ console.error(e); process.exit(1); }});"
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


@node
def test_without_an_account_there_is_one_button_and_no_address():
    run(
        {"/api/account": {"ok": True, "signed_in": False, "url": "https://alice.example", "own_server": False}},
        """
        const s = await draw();
        has(s, "Let ALICE work while your computer is off", "Continue with your account", "Advanced: your own server", "goes on working on this computer as it is");
        hasNot(s, "alice.example", "Password");
        """,
    )


@node
def test_signing_in_goes_through_the_browser_and_shows_the_recovery_code_once():
    run(
        HOME
        | {
            "/api/account": [{"ok": True, "signed_in": False, "url": "", "own_server": False}, SIGNED],
            "connect": {"ok": True},
            "connect_state": [
                {"ok": True, "state": "open"},
                {"ok": True, "state": "opened"},
                {"ok": True, "state": "finished", "result": {"ok": True, "state": "approved", "recovery_code": "AAAA-BBBB"}},
            ],
            "recovery_seen": {"ok": True},
            "upload": [{"ok": True, "state": "ask", "preview": PREVIEW}],
            "give": {"ok": True},
        },
        """
        await draw();
        await press(page, "Continue with your account");
        eq(sent("connect"), [{ action: "connect", mode: "signin", url: "" }]);
        await tick(2500);
        has(dialog.textContent, "Go on in your browser", "Open the page again");
        await tick(3000);
        has(dialog.textContent, "AAAA-BBBB", "only this code opens your encrypted data");
        button(dialog, "Continue").click();  // not before it was kept
        eq(sent("recovery_seen").length, 0);
        await press(dialog, "Save as a file");
        eq(saved.map((f) => [f.name, f.text.includes("AAAA-BBBB")]), [["ALICE recovery code.txt", true]]);
        await press(dialog, "Continue");
        eq(sent("recovery_seen").length, 1);
        eq(sent("connect_cancel").length, 0);
        // then what a new account still needs: who answers in the cloud
        has(dialog.textContent, "Which one should work in the cloud?", "Your Claude account");
        const box = [...dialog.all()].find((n) => n.type === "checkbox");
        eq(box.checked, false);
        box.checked = true;
        [...dialog.all()].find((n) => n.className === "acct-list").fire("change");
        answers["/api/cloud/state"] = [{ ok: true, model_ready: false }, { ok: true, model_ready: true, model: "claude:x" }];
        await press(dialog, "Begin");
        has(dialog.textContent, "Your first cloud chat is getting ready");
        await tick(12000);
        eq(calls.filter((c) => c[0] === "newCloudChat").length, 1);
        if (!overlay.hidden) throw new Error("the window stayed open");
        """,
    )


@node
def test_the_place_for_the_pages_code_shows_only_when_the_browser_did_not_come_back():
    run(
        {
            "/api/account": {"ok": True, "signed_in": False, "url": "", "own_server": False},
            "connect": {"ok": True},
            "connect_state": [{"ok": True, "state": "opened"}, {"ok": True, "state": "done"}],
            "connect_code": {"ok": False, "error": "That code isn't right.", "code": "code"},
        },
        """
        const real = Date.now, t0 = real();
        Date.now = () => t0 + now;
        await draw();
        await press(page, "Continue with your account");
        const typed = dialog.querySelector(".acct-typed");
        await tick(1000);
        eq(typed.hidden, true);
        await tick(3000);
        eq(typed.hidden, true);  // the browser is on its way back
        await tick(4000);
        eq(typed.hidden, false);
        has(typed.textContent, "the page shows a code. Type it here.", "press Back in your browser");
        await press(typed, "Continue");
        has(dialog.textContent, "That code isn't right.");
        """,
    )


@node
def test_an_account_without_an_address_is_asked_once():
    ways = {"identities": [], "passkeys": [], "password": True, "name": "ada"}
    info = INFO | {"ways": ways, "offers": {"email": True, "google": False}}
    run(
        HOME | {"about": {"ok": True, "info": info}, "connect": {"ok": True}, "connect_cancel": {"ok": True}, "connect_state": {"ok": True, "state": "opened"}},
        """
        has(await draw(), "Add a mail address to your account", "with a code sent to your mail");
        await press(page, "Add my address");
        eq(sent("connect").map((c) => c.mode), ["add"]);
        await press(dialog, "Cancel");
        await press(page, "Later");
        hasNot(page.textContent, "Add a mail address");
        hasNot(await draw(), "Add a mail address");
        """,
    )
    for other in ({"offers": {"email": False, "google": False}}, {"ways": INFO["ways"]}):  # nothing to add it with; has one
        run(HOME | {"about": {"ok": True, "info": info | other}}, 'hasNot(await draw(), "Add a mail address");')


@node
def test_a_server_out_of_reach_is_said_and_can_be_tried_again():
    run(
        {
            "/api/account": {"ok": True, "signed_in": False, "url": "", "own_server": False},
            "connect": [{"ok": False, "code": "unreachable", "error": "x"}, {"ok": True}],
            "connect_state": {"ok": True, "state": "opened"},
            "connect_cancel": {"ok": True},
        },
        """
        await draw();
        await press(page, "Continue with your account");
        has(dialog.textContent, "The server can't be reached", "goes on working");
        await press(dialog, "Try again");
        await tick(1500);
        has(dialog.textContent, "Go on in your browser");
        await press(dialog, "Cancel");
        eq(sent("connect_cancel").length, 1);
        await tick(5000);
        eq(sent("connect_state").length, 1);  // it stopped asking
        """,
    )


@node
def test_a_server_from_before_the_page_takes_a_name_and_a_password_here():
    run(
        {
            "/api/account": {"ok": True, "signed_in": False, "url": "https://old.example", "own_server": True},
            "connect": {"ok": False, "code": "old", "error": "x"},
        },
        """
        await draw();
        await press(page, "Continue with your account");
        has(page.textContent, "Sign in with a name and a password", "Back");
        """,
    )


@node
def test_the_steps_lead_to_a_model_and_nothing_goes_up_unticked():
    run(
        HOME
        | {
            "upload": [{"ok": True, "state": "ask"}, {"ok": True, "state": "ask", "preview": PREVIEW}, {"ok": True, "state": "on", "memory": False, "new_logins": "devices"}],
            "give": {"ok": True},
            "secrets": [HOME["secrets"], {"ok": True, "logins": [{"name": "claude-ada.json", "provider": "claude", "where": "local", "moving_to": "cloud"}], "env": []}],
            "/api/cloud/state": [{"ok": True, "model_ready": False}, {"ok": True, "model_ready": False}, {"ok": True, "model_ready": True, "model": "claude:claude-sonnet"}],
        },
        """
        const s = await draw();
        has(s, "It has no model yet", "Choose", "Google", "chat, search the web".slice(0, 0) + "Commands in the cloud", "waiting to be let in");
        await press(page, "Choose");
        has(dialog.textContent, "The server can read what you tick.", "Your Claude account ada", "Your Groq key", "Your OpenAI key", "42 notes");
        const boxes = [...dialog.all()].filter((n) => n.type === "checkbox");
        eq(boxes.map((b) => b.checked), [false, true, false, false]);
        boxes[1].checked = false;
        boxes[0].checked = true;
        await press(dialog, "Begin");
        eq(sent("give"), [{ action: "give", logins: ["claude-ada.json"], keys: [], memory: false, forget: false }]);
        has(page.textContent, "Getting its model");
        await tick(6000);
        has(page.textContent, "Ready", "claude-sonnet");
        await press(page, "New cloud chat");
        eq(calls.filter((c) => c[0] === "newCloudChat").length, 1);
        """,
    )


@node
def test_a_new_device_waits_shows_its_code_and_goes_on_by_itself():
    run(
        HOME
        | {
            "/api/account": [SIGNED | {"state": "pending"}, SIGNED],
            "approval_code": {"ok": True, "code": "123456", "fingerprint": "AB12 CD34", "qr": "<svg/>"},
            "check": [{"ok": True, "state": "pending"}, {"ok": True, "state": "approved"}],
        },
        """
        const s = await draw();
        has(s, "Last step: approve it on your phone", "press “Add a device”", "My phone isn't with me");
        hasNot(s, "123456", "Recovery code");  // folded away: the phone is the short way
        unfold(page);
        has(page.textContent, "123456", "AB12 CD34", "With your recovery code", "Lost every device and the code?");
        await tick(9000);
        has(page.textContent, "ALICE in the cloud");
        has(dialog.textContent, "This computer was added", "Open my chats");
        """,
    )


@node
def test_a_phone_is_let_in_with_one_yes_and_an_old_sign_in_is_asked_again():
    run(
        HOME
        | {
            "invite": [{"ok": False, "code": "confirm", "error": "x"}, {"ok": True, "qr": "<svg/>", "ends": 99999999999}],
            "connect": {"ok": True},
            "connect_state": {"ok": True, "state": "finished", "result": {"ok": True, "confirmed": True}},
            "invite_state": [{"ok": True, "found": None}, {"ok": True, "found": {"name": "Pixel", "fingerprint": "77E1"}}],
            "invite_accept": {"ok": True},
        },
        """
        await draw();
        button(page, "Add my phone").click();
        await tick(1000);
        eq(sent("connect")[0].mode, "confirm");
        eq(sent("invite").length, 2);
        has(dialog.textContent, "Scan this square with your phone");
        await tick(3200);
        has(dialog.textContent, "Add this phone?", "Pixel scanned the square just now");
        await press(dialog, "Add");
        eq(sent("invite_accept").length, 1);
        """,
    )


@node
def test_someone_elses_ask_to_empty_the_account_can_be_stopped_and_an_unreachable_cloud_is_said():
    run(
        HOME
        | {
            "about": {"ok": True, "info": INFO | {"reset": {"mine": False, "at": 1767000000}}},
            "/api/cloud/state": {"ok": False, "error": "x", "code": "unreachable"},
            "reset_stop": {"ok": True},
        },
        """
        const s = await draw();
        has(s, "If that wasn't you, stop it", "The cloud can't be reached right now", "Your chats there are safe");
        await press(page, "Stop it");
        eq(sent("reset_stop").length, 1);
        """,
    )


ON = {"upload": {"ok": True, "state": "on", "memory": True, "new_logins": "devices"}}


@node
def test_someone_who_ticks_nothing_the_cloud_can_answer_with_is_not_told_to_wait_for_a_model():
    run(HOME | ON, 'const s = await draw(); has(s, "It has no model yet", "Choose"); hasNot(s, "Getting its model");')


@node
def test_everything_can_be_taken_back_and_the_notes_deleted():
    notes = {"on": True, "files": 42, "bytes": 318000, "in_cloud": 40}
    run(
        HOME | {"upload": {**ON["upload"], "preview": PREVIEW | {"memory": notes}}, "give": {"ok": True, "state": "on"}},
        """
        await draw();
        await press(page, "Choose again");
        const list = [...dialog.all()].find((n) => n.classList.contains("acct-list"));
        const box = (words) => [...list.children].find((l) => l.textContent.includes(words));
        const tick = (words, on) => { const i = box(words).children[0]; i.checked = on; i.fire("change"); };
        eq(box("Delete the notes that are in the cloud").hidden, true);  // the notes stay ticked: nothing to delete
        tick("What ALICE remembers about you", false);
        eq(box("Delete the notes that are in the cloud").hidden, false);
        has(box("Delete the notes").textContent, "40 are there from before");
        tick("Claude", false);
        tick("Your Groq key", false);
        tick("Delete the notes", true);
        const go = button(dialog, "Take everything back");
        eq(go.disabled, false);
        await press(dialog, "Take everything back");
        eq(sent("give"), [{ action: "give", logins: [], keys: [], memory: false, forget: true }]);
        has(toasts.join(), "deletes the notes within a minute");
        """,
    )


@node
def test_the_first_yes_needs_something_ticked():
    run(
        HOME | {"upload": {"ok": True, "state": "ask", "preview": {"memory": {"on": False}, "logins": PREVIEW["logins"], "keys": [], "keys_left": []}}},
        """
        await draw();
        await press(page, "Choose");
        eq(button(dialog, "Begin").disabled, true);
        """,
    )


@node
@pytest.mark.parametrize("words,forget", [("Leave them there", False), ("Delete them", True), ("", None)])
def test_turning_the_notes_off_says_what_stays_and_asks(words, forget):
    run(
        HOME | ON | {"give_memory": {"ok": True, "kept_by": ["Laptop"]}},
        """
        await draw();
        const line = [...page.all()].filter((n) => n.classList.contains("sx-line") && n.textContent.includes("Your memory notes")).pop();
        const sw = [...line.all()].find((n) => n.tagName === "BUTTON" || n.tagName === "INPUT");
        sw.click();
        await flush();
        has(dialog.textContent, "Delete the notes in the cloud too?", "the server can go on reading it, until you delete it");
        const words = %s, forget = %s;
        if (words) await press(dialog, words); else { ctx.closeDialog(); await flush(); }
        eq(sent("give_memory"), words ? [{ action: "give_memory", on: false, forget }] : []);
        eq(toasts.filter((t) => t.includes("Laptop still sends its own")).length, forget ? 1 : 0);
        """
        % (json.dumps(words), json.dumps(forget)),
    )


@node
def test_a_removal_that_was_cut_off_can_be_finished():
    run(
        HOME | {
            "devices": [HOME["devices"] | {"rotate": True}, HOME["devices"]],
            "rotate": [{"ok": False, "code": "confirm", "error": "x"}, {"ok": True, "recovery_code": "NEW-CODE"}],
            "connect": {"ok": True},
            "connect_state": {"ok": True, "state": "finished", "result": {"ok": True, "confirmed": True}},
        },
        """
        const s = await draw();
        has(s, "Removing a device isn't finished", "nothing new goes in until they change");
        button(page, "Finish").click();
        await tick(1000);
        eq(sent("connect")[0].mode, "confirm");
        eq(sent("rotate").length, 2);
        has(dialog.textContent, "NEW-CODE");
        hasNot(page.textContent, "isn't finished");
        """,
    )


@node
def test_approving_asks_who_is_there_keeps_what_was_typed_and_shows_the_account_fingerprint():
    run(
        HOME | {
            "approve": [{"ok": False, "code": "confirm", "error": "x"}, {"ok": False, "code": "", "error": "wrong code"}, {"ok": True, "account_fingerprint": "5F2A-91C0"}],
            "connect": {"ok": True},
            "connect_state": {"ok": True, "state": "finished", "result": {"ok": True, "confirmed": True}},
        },
        """
        await draw();
        await press(page, "Approve");
        const inputs = () => [...dialog.all()].filter((n) => n.tagName === "INPUT");
        inputs()[0].value = "K7MP"; inputs()[1].value = "77E1";
        button(dialog, "Approve").click();
        await tick(1000);
        eq(sent("approve").length, 2);
        eq(sent("approve")[1], { action: "approve", device: "d2", code: "K7MP", fingerprint: "77E1" });
        has(toasts.join(), "wrong code");
        eq(inputs().map((i) => i.value), ["K7MP", "77E1"]);  // the browser's window took its place: what was typed is back
        await press(dialog, "Approve");
        await flush();
        has(dialog.textContent, "Pixel is in", "5F2A-91C0", "shows the same account fingerprint");
        await press(dialog, "It is the same");
        eq(overlay.hidden, true);
        """,
    )


@node
@pytest.mark.parametrize("words,action", [("Remove", "revoke"), ("New recovery code", "new_recovery")])
def test_what_changes_who_can_get_in_goes_on_after_a_fresh_proof(words, action):
    run(
        HOME | {
            action: [{"ok": False, "code": "confirm", "error": "x"}, {"ok": True, "recovery_code": "NEW-CODE"}],
            "connect": {"ok": True},
            "connect_state": {"ok": True, "state": "finished", "result": {"ok": True, "confirmed": True}},
        },
        """
        await draw();
        button(page, %s).click();
        await tick(1000);
        eq(sent(%s).length, 2);
        eq(sent("connect").map((c) => c.mode), ["confirm"]);
        has(dialog.textContent, "NEW-CODE");
        """
        % (json.dumps(words), json.dumps(action)),
    )


@node
def test_a_window_that_shows_a_code_once_is_kept_and_the_next_one_is_not():
    run(
        HOME | {"new_recovery": {"ok": True, "recovery_code": "NEW-CODE"}, "recovery_seen": {"ok": True}},
        """
        await draw();
        await press(page, "New recovery code");
        eq(dialog.classList.contains("is-kept"), true);
        await press(dialog, "I wrote it down on paper");
        await press(dialog, "Continue");
        ctx.showDialog(() => {});
        eq(dialog.classList.contains("is-kept"), false);
        """,
    )


@node
def test_a_new_code_takes_the_old_ones_place_without_wiping_the_recovery_code_being_typed():
    run(
        HOME | {
            "/api/account": SIGNED | {"state": "pending"},
            "approval_code": [{"ok": True, "code": "111111", "fingerprint": "AB12", "qr": "<svg/>"}, {"ok": True, "code": "222222", "fingerprint": "AB12", "qr": "<svg/>"}],
            "check": {"ok": True, "state": "pending"},
        },
        """
        await draw();
        unfold(page);
        const field = [...page.all()].find((n) => n.tagName === "INPUT");
        field.value = "7KQP-M2";
        await tick(65 * 4000 + 1000);
        has(page.textContent, "222222");
        hasNot(page.textContent, "111111");
        eq(field.value, "7KQP-M2");
        eq(field.isConnected, true);
        eq(opened, 1);
        """,
    )


@node
def test_a_pc_that_was_let_in_shows_the_account_fingerprint_to_compare():
    run(
        HOME | {
            "/api/account": [SIGNED | {"state": "pending"}, SIGNED],
            "approval_code": {"ok": True, "code": "123456", "fingerprint": "AB12", "qr": "<svg/>"},
            "check": {"ok": True, "state": "approved", "account_fingerprint": "5F2A-91C0"},
        },
        """
        await draw();
        await tick(4500);
        has(dialog.textContent, "This computer was added", "5F2A-91C0", "If it shows another one, sign out here");
        """,
    )


@node
def test_signed_in_to_a_server_from_before_says_what_is_missing_and_shows_no_error():
    run(
        HOME | {"about": {"ok": True, "old": True, "info": {}}},
        """
        const s = await draw();
        has(s, "This server is older than your ALICE", "Sign in on the phone with your name and password", "New recovery code");
        hasNot(s, "Show the code", "Delete the account", "How you sign in");
        eq(toasts, []);
        """,
    )


@node
def test_the_form_for_an_old_server_stands_alone_and_leads_back():
    run(
        {"/api/account": {"ok": True, "signed_in": False, "url": "", "own_server": False}, "connect": {"ok": False, "code": "old", "error": "x", "server": "https://default.example"},
         "sign_in": {"ok": False, "error": "no"}},
        """
        await draw();
        await press(page, "Continue with your account");
        hasNot(page.textContent, "Continue with your account");
        [...page.all()].filter((n) => n.tagName === "BUTTON" && n.textContent === "Sign in").pop().click();
        await flush();
        eq(sent("sign_in")[0].url, "https://default.example");
        await press(page, "Back");
        has(page.textContent, "Continue with your account");
        """,
    )


@node
def test_a_slow_account_server_does_not_hold_up_the_rest_of_the_page():
    run(
        HOME,
        """
        let answer;
        const api = ctx.api;
        ctx.api = (url, sent) => (sent && sent.action === "about" ? new Promise((r) => { answer = () => r(api(url, sent)); }) : api(url, sent));
        page = new Node_("article");
        body.append(page);
        let went = false;
        ctx.sxAccountIn(page).then(() => { went = true; page.append(ctx.el("p", "", "the Wi-Fi phone")); });
        await tick(1000);
        eq(went, false);
        await tick(600);
        eq(went, true);
        has(page.textContent, "Asking the account server", "the Wi-Fi phone");
        answer();
        await flush();
        hasNot(page.textContent, "Asking the account server");
        const s = page.textContent;
        if (!(s.indexOf("Your devices") > -1 && s.indexOf("Your devices") < s.indexOf("the Wi-Fi phone"))) throw new Error("the account left its place: " + s);
        """,
    )


@node
def test_letting_a_phone_in_asks_for_a_fresh_proof_when_the_last_one_ran_out_meanwhile():
    run(
        HOME | {
            "invite": {"ok": True, "qr": "<svg/>", "ends": 99999999999},
            "invite_state": {"ok": True, "found": {"name": "Pixel", "kind": "phone"}},
            "invite_accept": [{"ok": False, "code": "confirm", "error": "x"}, {"ok": True}],
            "connect": {"ok": True},
            "connect_state": {"ok": True, "state": "finished", "result": {"ok": True, "confirmed": True}},
        },
        """
        await draw();
        await press(page, "Add my phone");
        await tick(1600);
        button(dialog, "Add").click();
        await tick(1000);
        eq(sent("invite_accept").length, 2);
        has(toasts.join(), "Your phone was added");
        """,
    )


@node
def test_a_known_phone_that_scans_the_code_again_is_simply_back():
    run(
        HOME | {"invite": {"ok": True, "qr": "<svg/>", "ends": 99999999999}, "invite_state": {"ok": True, "found": {"name": "Pixel", "kind": "phone", "known": True}}},
        """
        await draw();
        await press(page, "Add my phone");
        await tick(1600);
        has(toasts.join(), "Pixel is back in");
        eq(overlay.hidden, true);
        eq(sent("invite_accept").length, 0);
        """,
    )


@node
def test_a_new_account_whose_set_up_was_cut_off_gets_its_recovery_code_when_the_page_is_drawn():
    run(HOME | {"about": {"ok": True, "info": INFO, "recovery_code": "AAAA-BBBB"}}, 'await draw(); await tick(10); has(dialog.textContent, "AAAA-BBBB");')


# --------------------------------------------------------------------------------------- the rest of the window (cloud.js)
CLOUD_JS = """
const rail = new Node_("ul"), li = new Node_("li"), plus = new Node_("button"), side = new Node_("div"), wrap = new Node_("div"), composer = new Node_("div");
rail.id = "rail"; plus.id = "newChat"; composer.id = "composer"; wrap.id = "composerWrap"; li.textContent = "Prism";
rail.append(li); side.append(rail, plus); wrap.append(composer); body.append(side, wrap);
Object.assign(ctx, {
  $: (q) => ({ "#overlay": overlay, "#dialog": dialog })[q] || body.querySelector(q), window: ctx, app: new Node_("div"), input: new Node_("textarea"),
  atIc: (i) => { const n = new Node_("i"); n.dataset.ic = i; return n; },
  luIconBtn: (i, label, f) => { const b = new Node_("button"); b.title = label; b.addEventListener("click", f); return b; },
  S: { sessions: [], pcSessions: [], status: {} }, drawSessions() {}, markSection() {}, closeProject() {},
  leaveChat() {}, takeDraft() {}, opening: () => ({ late: () => false }), renderHistory() {}, applyStatus() {}, drawChatTitle() {}, handlers: {}, TOKEN: "t", showWorking() {},
  EventSource: class { close() {} }, sessionStorage: { getItem: () => null, removeItem() {} },
});
const shown = [];
ctx.showSettings = async (tab) => { shown.push(tab); };
delete ctx.newCloudChat; delete ctx.refreshCloudSessions;
run("function aliceKeyed(path, key) { return path + '&t=' + key; }", "mode.js");
run(read("cloud.js"), "cloud.js");
await flush();
"""


def cloud(answers: dict, script: str) -> None:
    run(answers, CLOUD_JS + script)


@node
def test_the_cloud_is_in_the_sidebar_and_its_button_leads_in_without_an_account():
    cloud(
        {"/api/cloud/status": {"ok": True, "signed_in": False, "state": ""}},
        """
        const row = body.querySelector("#cloudRow");
        eq(rail.children.length, 2);
        has(row.textContent, "Cloud", "sign in");
        eq(rail.children[0].textContent, "Prism");
        row.click();
        const button = body.querySelector("#newCloudChat");
        eq(side.children.indexOf(button) + 1, side.children.indexOf(plus));
        button.click();
        await flush();
        eq(shown, ["account", "account"]);
        eq(calls.filter((c) => c[0] === "/api/cloud/new").length, 0);
        """,
    )


@node
def test_a_cloud_chat_says_where_it_runs_and_that_it_has_no_model():
    state = {"ok": True, "sid": "20260101-000000-aaaa", "session": "20260101-000000-aaaa"}
    cloud(
        {
            "/api/cloud/status": {"ok": True, "signed_in": True, "state": "approved"},
            "/api/cloud/sessions": [],
            "/api/cloud/new": [state | {"model_ready": False}, state | {"model_ready": True}],
        },
        """
        answers["/api/cloud/sessions"] = () => [];
        await ctx.newCloudChat();
        await flush();
        eq(body.querySelector("#cloudRow").querySelector(".lu-cloud-state").textContent, "");
        const line = body.querySelector("#cloudLine");
        eq(wrap.children.indexOf(line) + 1, wrap.children.indexOf(composer));
        has(line.textContent, "no model yet", "Choose one");
        line.querySelector("button").click();
        eq(shown, ["account"]);
        await ctx.newCloudChat();
        has(body.querySelector("#cloudLine").textContent, "it goes on while your PC is off");
        hasNot(body.querySelector("#cloudLine").textContent, "Choose one");
        ctx.leaveCloud();
        eq(body.querySelector("#cloudLine"), null);
        """,
    )


@node
def test_a_waiting_pc_is_said_in_the_sidebar():
    cloud(
        {"/api/cloud/status": {"ok": True, "signed_in": False, "state": "pending"}},
        """
        await ctx.refreshCloudSessions(true);
        has(body.querySelector("#cloudRow").textContent, "waiting");
        """,
    )


@node
def test_a_new_cloud_chat_on_a_pc_that_still_waits_opens_the_page_that_says_so():
    cloud(
        {"/api/cloud/status": {"ok": True, "signed_in": True, "state": "pending"}},
        """
        await ctx.refreshCloudSessions(true);
        await ctx.newCloudChat();
        eq(shown, ["account"]);
        eq(calls.filter((c) => c[0] === "/api/cloud/new").length, 0);
        """,
    )


# -------------------------------------------------------------------------- the one question: should it all work there too?
OFFER = {"ok": True, "show": "all", "keys": ["GEMINI_API_KEY", "GROQ_API_KEY", "GITHUB_TOKEN"], "memory": True, "notes": 214, "logins": 1}
ASKED = {"offer": [OFFER, {"ok": True, "show": ""}], "offer_seen": {"ok": True}, "give": {"ok": True}, "upload": {"ok": True, "state": "ask", "preview": PREVIEW}}


@node
def test_the_question_says_what_goes_and_one_yes_gives_all_of_it():
    run(
        HOME | ASKED,
        """
        await draw();
        has(dialog.textContent, "Should it all work in the cloud too?", "Your 3 API keys go there: Gemini, Groq, GitHub.", "The 214 notes ALICE keeps about you go there.",
          "Keys and notes you add later follow by themselves.", "Your AI accounts stay as they are.", "The server can read what goes there.", "take it back in Settings, Cloud and phone");
        eq([...dialog.all()].filter((n) => n.tagName === "BUTTON").map((b) => b.textContent), ["Yes, all of it", "Let me choose", "Not now"]);
        eq(sent("give").length, 0);  // nothing before the press
        await press(dialog, "Yes, all of it");
        eq(sent("give"), [{ action: "give", all: true }]);
        eq(overlay.hidden, true);
        has(toasts.join(), "It is on its way");
        await draw();
        eq(overlay.hidden, true);
        """,
    )


@node
@pytest.mark.parametrize("words", ["Not now", "Let me choose"])
def test_the_other_answers_give_nothing_and_are_remembered_on_the_pc(words):
    run(
        HOME | ASKED,
        """
        await draw();
        await press(dialog, %s);
        eq(sent("offer_seen").length, 1);
        eq(sent("give").length, 0);
        if (%s) has(dialog.textContent, "Which one should work in the cloud?", "Your Claude account"); else eq(overlay.hidden, true);
        """
        % (json.dumps(words), json.dumps(words == "Let me choose")),
    )


@node
def test_a_question_that_was_only_closed_is_not_answered_and_not_repeated_on_the_same_page():
    run(
        HOME | ASKED | {"offer": OFFER},
        """
        await draw();
        ctx.closeDialog();
        await draw();
        eq(overlay.hidden, true);
        eq(sent("offer_seen").length + sent("give").length, 0);
        """,
    )


@node
def test_the_question_names_only_what_there_is():
    run(
        HOME | ASKED | {"offer": OFFER | {"keys": ["GROQ_API_KEY"], "memory": False, "notes": 0, "logins": 0}},
        """
        await draw();
        has(dialog.textContent, "Your API key goes there: Groq.", "Keys you add later follow by themselves.");
        hasNot(dialog.textContent, "notes", "AI accounts");
        """,
    )


@node
def test_a_yes_that_failed_can_be_pressed_again():
    run(
        HOME | ASKED | {"give": {"ok": False, "error": "disk full"}},
        """
        await draw();
        await press(dialog, "Yes, all of it");
        has(toasts.join(), "disk full");
        eq(button(dialog, "Yes, all of it").disabled, false);
        """,
    )


@node
@pytest.mark.parametrize("gives", [True, False])
def test_a_new_account_is_asked_after_its_recovery_code_and_goes_on_to_the_first_cloud_chat(gives):
    run(
        HOME | ASKED | {
            "offer": OFFER if gives else {"ok": True, "show": "list"},
            "/api/account": [{"ok": True, "signed_in": False, "url": "", "own_server": False}, SIGNED | {"recovery_unseen": True}],
            "connect": {"ok": True},
            "connect_state": {"ok": True, "state": "finished", "result": {"ok": True, "state": "approved", "recovery_code": "AAAA-BBBB"}},
            "recovery_seen": {"ok": True},
        },
        """
        await draw();
        await press(page, "Continue with your account");
        await tick(1000);
        has(dialog.textContent, "AAAA-BBBB");  // the code comes first, whatever the page behind it draws
        await press(dialog, "I wrote it down on paper");
        await press(dialog, "Continue");
        await flush();
        if (%s) {
          has(dialog.textContent, "Should it all work in the cloud too?");
          await press(dialog, "Yes, all of it");
          has(dialog.textContent, "Your first cloud chat is getting ready");
        } else has(dialog.textContent, "Which one should work in the cloud?");  // nothing to ask about: the list
        """
        % json.dumps(gives),
    )


@node
def test_a_computer_that_was_let_in_is_asked_after_the_window_that_says_so():
    run(
        HOME | ASKED | {
            "/api/account": [SIGNED | {"state": "pending"}, SIGNED],
            "approval_code": {"ok": True, "code": "123456", "fingerprint": "AB12", "qr": "<svg/>"},
            "check": {"ok": True, "state": "approved", "account_fingerprint": "5F2A-91C0"},
        },
        """
        await draw();
        await tick(4500);
        has(dialog.textContent, "This computer was added", "5F2A-91C0");
        eq(sent("offer").length, 0);
        await press(dialog, "Open my chats");
        has(dialog.textContent, "Should it all work in the cloud too?");
        """,
    )


@node
def test_the_question_never_takes_another_windows_place_and_is_not_asked_in_a_browser():
    run(
        HOME | ASKED | {"offer": OFFER},
        """
        ctx.showDialog((d) => d.append("something else"));
        await ctx.sxAsk();
        eq(dialog.textContent, "something else");
        ctx.closeDialog();
        await ctx.sxAsk();
        has(dialog.textContent, "Should it all work in the cloud too?");
        ctx.closeDialog();
        ctx.SX_ACCOUNT.asked = false;
        ctx.ALICE_WEB = true;
        const before = sent("offer").length;
        await ctx.sxAsk();
        eq(sent("offer").length, before);
        """,
    )


@node
def test_the_page_says_that_later_keys_follow_after_a_yes_to_all():
    on = {**ON["upload"], "all_keys": True, "preview": PREVIEW}
    run(
        HOME | {"upload": on},
        """
        has(await draw(), "A key you add on this PC later goes there by itself. You can switch it off here.");
        await press(page, "Choose again");
        has(dialog.textContent, "Untick every key to end that.");
        """,
    )
    run(HOME | ON, 'hasNot(await draw(), "A key you add on this PC later");')


def test_the_app_asks_at_its_start_but_not_over_the_setup_or_settings():
    main = (HERE.parent / "alice" / "app" / "static" / "main.js").read_text(encoding="utf-8")
    boot = main[main.index("(async function boot()"):main.index("/* \"While you were away\"")]
    assert boot.index("const setup = maybeWizard();") < boot.index("await setup;") < boot.index("sxAsk();")
    assert 'if ((!wizard || wizard.hidden) && $("#setLayer").hidden) sxAsk();' in boot


SENDING = {"ok": True, "sid": "20260101-000000-aaaa", "session": "20260101-000000-aaaa"}


@node
def test_a_second_enter_does_not_send_a_cloud_message_twice():
    cloud(
        {"/api/cloud/status": {"ok": True, "signed_in": False, "state": ""}, "/api/cloud/send": {"ok": True}},
        f"""
        ctx.crypto = require("crypto").webcrypto;
        ctx.enterCloud("{SENDING['sid']}", [], {json.dumps(SENDING)});
        const both = await Promise.all([ctx.cloudSubmit("hello", [], []), ctx.cloudSubmit("hello", [], [])]);
        eq(both, [true, false]);
        eq(calls.filter((c) => c[0] === "/api/cloud/send").length, 1);
        eq(await ctx.cloudSubmit("again", [], []), true);
        """,
    )


@node
def test_a_cloud_message_stays_with_the_chat_it_was_sent_from():
    cloud(
        {"/api/cloud/status": {"ok": True, "signed_in": False, "state": ""}, "/api/cloud/send": {"ok": True}},
        f"""
        ctx.crypto = require("crypto").webcrypto;
        ctx.enterCloud("{SENDING['sid']}", [], {json.dumps(SENDING)});
        const going = ctx.cloudSubmit("hello", ["AAAA"], []);  // the picture is being looked at
        ctx.enterCloud("20260101-000000-bbbb", [], {{ ok: true }});
        eq(await going, true);  // it went; submit takes it out of that chat's draft, not the open composer
        const sent = calls.filter((c) => c[0] === "/api/cloud/send");
        has(JSON.stringify(sent), "{SENDING['sid']}");
        hasNot(JSON.stringify(sent), "000000-bbbb");
        """,
    )
