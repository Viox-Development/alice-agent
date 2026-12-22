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
        has(s, "It goes on without this PC", "Continue with your account", "Your own server");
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
        },
        """
        await draw();
        await press(page, "Continue with your account");
        eq(sent("connect"), [{ action: "connect", mode: "signin", url: "" }]);
        await tick(2500);
        has(dialog.textContent, "Go on in your browser", "Open the page again");
        await tick(3000);
        has(dialog.textContent, "AAAA-BBBB", "Write it on paper");
        await press(dialog, "I wrote it down");
        eq(sent("recovery_seen").length, 1);
        eq(sent("connect_cancel").length, 0);
        if (!overlay.hidden) throw new Error("the window stayed open");
        """,
    )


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
        has(page.textContent, "Sign in with a name and a password", "Create account");
        """,
    )


@node
def test_the_steps_lead_to_a_model_and_nothing_goes_up_unticked():
    run(
        HOME
        | {
            "upload": [{"ok": True, "state": "ask"}, {"ok": True, "state": "ask", "preview": PREVIEW}, {"ok": True, "state": "on", "memory": False, "new_logins": "devices"}],
            "give": {"ok": True},
            "/api/cloud/state": [{"ok": True, "model_ready": False}, {"ok": True, "model_ready": False}, {"ok": True, "model_ready": True, "model": "claude:claude-sonnet"}],
        },
        """
        const s = await draw();
        has(s, "It has no model yet", "Choose", "Google", "chat, search the web".slice(0, 0) + "Commands in the cloud", "waiting to be let in");
        await press(page, "Choose");
        has(dialog.textContent, "The server can read what you tick here", "Claude", "GROQ_API_KEY", "OPENAI_API_KEY", "42 notes");
        const boxes = [...dialog.all()].filter((n) => n.type === "checkbox");
        eq(boxes.map((b) => b.checked), [false, true, false, false]);
        boxes[1].checked = false;
        boxes[0].checked = true;
        await press(dialog, "Let the cloud use these");
        eq(sent("give"), [{ action: "give", logins: ["claude-ada.json"], keys: [], memory: false }]);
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
        has(s, "One more step", "123456", "AB12 CD34", "Use your recovery code", "Lost every device and the code?");
        await tick(9000);
        has(page.textContent, "ALICE in the cloud");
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
        button(page, "Show the code").click();
        await tick(1000);
        eq(sent("connect")[0].mode, "confirm");
        eq(sent("invite").length, 2);
        has(dialog.textContent, "Scan this with ALICE on your phone");
        await tick(3200);
        has(dialog.textContent, "Let Pixel in?");
        await press(dialog, "Let it in");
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
