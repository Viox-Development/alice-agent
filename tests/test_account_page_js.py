"""The sign-in page's own script, run in node on the real HTML (account_page.js): every view, what it sends, and what
it says when something is refused. The server's side of the same steps is tests/test_account_link.py."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from alice.app.server import STATIC

HERE = Path(__file__).parent
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
pytestmark = needs_node


def run(script: str) -> None:
    code = (HERE / "account_page.js").read_text(encoding="utf-8").replace("__dirname", json.dumps(str(HERE)))
    code += f"\n(async () => {{ {script} }})().catch((e) => {{ console.error(e); process.exit(1); }});"
    r = subprocess.run(["node", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-3000:]


def test_a_mailed_code_leads_to_a_new_account_and_back_to_the_app():
    run("""
        passkeys({ id: "x" });
        answers.open = OPEN;
        answers.email = { next: "code", hint: "a•••@example.com" };
        answers["email/code"] = { next: [[400, { error: "That code isn't right.", code: "code" }], { next: "create", hint: "a•••@example.com" }] };
        answers.create = DONE;
        await load();
        eq(view(), "ways");
        has("Continue to ALICE", "Continue with Google", "Workstation", "Go on only if you just started this there", "Make an account without e-mail");
        eq(doc.documentElement.attrs["data-mode"], "light");
        $("address").value = "ada@example.com";
        await press("mail");
        eq(sent("email"), [{ link: "LINK", lang: "en", email: "ada@example.com" }]);
        eq(view(), "code");
        has("Look at your mail", "a•••@example.com", "New code in 30 s");
        if (!$("again").disabled) throw new Error("a new code can be asked for at once");
        $("digits").value = "111 111";
        await press("code");
        eq(view(), "code");
        has("That code isn't right.");
        eq($("digits").value, "");
        $("digits").value = "222222";
        await press("code");
        eq(view(), "create");
        has("You are new here", "You can delete the account");
        hasNot("That code isn't right.");
        await press("create");
        eq(view(), "done");
        has("Done", "ABCD-EFGH", "If ALICE doesn't go on by itself");
        eq(went, []);
        await tick(800);
        eq(went, [DONE.back]);  // it goes back by itself
        eq($("back").href, DONE.back);
        """)


def test_a_new_code_can_be_asked_for_after_half_a_minute_and_another_address_given():
    run("""
        answers.open = OPEN;
        answers.email = { next: "code", hint: "a•••@example.com" };
        await load();
        $("address").value = "ada@example.com";
        await press("mail");
        await tick(29000);
        has("New code in 1 s");
        await tick(1100);
        has("Send a new code");
        await press("again");
        eq(sent("email").map((x) => x.email), ["ada@example.com", "ada@example.com"]);
        has("New code in 30 s");
        [...$("v-code").all()].find((n) => n.dataset.to === "ways").fire("click");
        eq(view(), "ways");
        """)


def test_google_leaves_the_page_and_what_it_found_is_shown_on_the_way_back():
    run("""
        answers.open = { ...OPEN, next: "create", hint: "a•••@gmail.com" };
        answers.google = { url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" };
        await load();
        eq(view(), "create");  // back from Google: nobody yet
        has("a•••@gmail.com");
        await back("create");
        await press("google");
        eq(went, ["https://accounts.google.com/o/oauth2/v2/auth?x=1"]);
        """)
    run("""
        answers.open = { ...OPEN, error: "Google didn't confirm who you are. Try again, or sign in another way." };
        await load();
        eq(view(), "ways");
        has("Google didn't confirm who you are");
        """)


def test_the_page_loaded_again_goes_on_where_it_was():
    run("""
        answers.open = { ...OPEN, next: "code", hint: "a•••@example.com" };
        await load();
        eq(view(), "code");
        await tick(31000);
        await press("again");  // the page doesn't know the address any more: it asks for it
        eq(view(), "ways");
        eq(sent("email"), []);
        """)
    run("""
        answers.open = { ...OPEN, ...DONE };
        await load();
        eq(view(), "done");
        has("ABCD-EFGH");
        """)


def test_the_app_on_a_phone_is_opened_and_without_a_way_back_the_code_is_typed():
    run("""
        answers.open = { ...OPEN, ...DONE, back: "alice://linked?link=LINK&code=ABCDEFGH" };
        await load();
        await tick(800);
        eq(went, ["alice://linked?link=LINK&code=ABCDEFGH"]);
        """)
    run("""
        answers.open = { ...OPEN, ...DONE, back: "" };
        await load();
        await tick(5000);
        eq(went, []);
        has("Type this code in ALICE:", "ABCD-EFGH");
        hasNot("Back to ALICE");
        """)


def test_a_passkey_signs_in_and_makes_an_account():
    run("""
        passkeys({ id: "cred" });
        answers.open = OPEN;
        answers.passkey = answers["passkey/new"] = { publicKey: { challenge: "ch" } };
        answers["passkey/finish"] = [400, { error: "This passkey isn't known here." }];
        answers["passkey/new/finish"] = DONE;
        await load();
        await press("passkey");
        eq(sent("passkey/finish"), [{ link: "LINK", lang: "en", challenge: "ch", credential: { id: "cred" } }]);
        eq(view(), "ways");
        has("This passkey isn't known here.");
        await press("to-new");
        eq(view(), "new");
        has("Without e-mail there is no code to fall back on");
        await press("new-passkey");
        eq(calls.filter((c) => c[0].startsWith("browser")).map((c) => c[0]), ["browser get", "browser create"]);
        eq(view(), "done");
        """)
    run("""
        passkeys(null);  // the person closed the browser's window
        answers.open = OPEN;
        answers.passkey = { publicKey: { challenge: "ch" } };
        await load();
        await press("passkey");
        has("No passkey was used");
        if ($("passkey").disabled) throw new Error("it can't be tried again");
        """)


def test_a_browser_or_a_server_without_passkeys_doesnt_offer_them():
    run("""
        answers.open = OPEN;
        await load();
        if (!$("passkey").hidden || !$("new-passkey").hidden) throw new Error("passkeys are offered");
        """)
    run("""
        passkeys({ id: "x" });
        answers.open = { ...OPEN, passkey: false, google: false, email: false };
        await load();
        hasNot("Fingerprint", "Continue with Google", "Send me a code");
        eq($("or").hidden, true);
        has("Name and password", "Make an account");
        """)


def test_a_name_and_a_password_with_an_authenticator():
    run("""
        answers.open = OPEN;
        answers.password = [401, { error: "The name, password or code is wrong." }];
        answers.totp = { text: "ABCD EFGH", uri: "otpauth://x", modules: ["101", "010", "101"] };
        answers["password/new"] = { next: [[400, { error: "That name is taken." }], DONE] };
        await load();
        await press("password");
        eq(view(), "password");
        $("user").value = "ada"; $("secret").value = "correct horse battery"; $("otp").value = "123456";
        await press("login");
        eq(sent("password"), [{ link: "LINK", lang: "en", name: "ada", password: "correct horse battery", totp_code: "123456" }]);
        has("The name, password or code is wrong.");
        eq($("otp").value, "");
        await back("password");
        await press("to-new");
        await press("new-password");
        eq(view(), "newpass");
        $("nuser").value = "ada"; $("nsecret").value = "correct horse battery";
        await press("signup");
        eq(view(), "totp");
        has("ABCD EFGH", "Add the second step");
        eq($("qr").children[0].children[0].attrs.d, "M0 0h1v1h-1zM2 0h1v1h-1zM1 1h1v1h-1zM0 2h1v1h-1zM2 2h1v1h-1z");
        $("notp").value = "654321";
        await press("prove");
        has("That name is taken.");
        eq(view(), "totp");
        await press("prove");
        eq(sent("password/new")[1], { link: "LINK", lang: "en", name: "ada", password: "correct horse battery", totp_code: "" });
        eq(view(), "done");
        """)


def test_adding_a_way_and_confirming_make_no_account():
    run("""
        passkeys({ id: "cred" });
        answers.open = { ...OPEN, mode: "add" };
        answers["passkey/new"] = { publicKey: { challenge: "ch" } };
        answers["passkey/new/finish"] = DONE;
        await load();
        has("Another way to sign in");
        hasNot("Make an account");
        await press("password");
        eq(view(), "newpass");
        await back("newpass");
        eq(view(), "ways");  // there is no "make an account" here to go back to
        await press("passkey");  // made, not used
        eq(sent("passkey"), []);
        eq(sent("passkey/new").length, 1);
        eq(view(), "done");
        """)
    run("""
        answers.open = { ...OPEN, mode: "confirm" };
        await load();
        has("Is it you?", "so that nobody else can do this with your computer");
        hasNot("Make an account");
        await press("password");
        eq(view(), "password");
        """)


def test_what_ends_the_page_is_said_and_leaves_no_form():
    for code, error, title in (
        ("gone", "x", "This page ran out"),
        ("elsewhere", "x", "This page is open in another browser"),
        ("full", "This server has no room for new accounts.", "There is no room right now"),
        ("closed", "This server isn't taking new accounts.", "No new accounts"),
    ):
        run(f"""
            answers.open = [403, {{ error: {json.dumps(error)}, code: {json.dumps(code)} }}];
            await load();
            eq(view(), "stop");
            has({json.dumps(title)});
            """ + (f"has({json.dumps(error)});" if code in ("full", "closed") else ""))
    run("""
        place.hash = "";
        await load();
        eq(view(), "stop");
        has("Continue with your account", "What is ALICE Lumière?");
        eq(calls, []);
        """)


def test_a_dropped_connection_is_said_and_the_same_step_works_again():
    run("""
        answers.open = OPEN;
        answers.email = { next: "code", hint: "a" };
        await load();
        offline = true;
        await press("mail");
        has("The server can't be reached. Check your connection and try again.");
        eq(view(), "ways");
        offline = false;
        await press("mail");
        eq(view(), "code");
        """)


def test_a_full_server_still_signs_its_people_in():
    run("""
        answers.open = { ...OPEN, signup: "full" };
        await load();
        eq(view(), "ways");
        hasNot("Make an account");
        """)


def test_the_page_never_puts_the_servers_words_in_as_html():
    src = (STATIC / "account-page.js").read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|console\.", src)
    html = (STATIC / "account.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'id="([\w-]+)"', html))
    assert {i for i in re.findall(r'\$\("([\w-]+)"\)', src)} <= ids
    assert {"v-" + v for v in re.findall(r'show\("(\w+)"', src)} | {"v-" + v for v in re.findall(r'data-to="(\w+)"', html)} <= ids
