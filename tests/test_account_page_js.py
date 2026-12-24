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
        answers.email = { next: "code", address: "ada@example.com" };
        answers["email/code"] = { next: [[400, { error: "That code isn't right.", code: "code" }], { next: "create", address: "ada@example.com" }] };
        answers.create = DONE;
        answers.picked = { next: [{ picked: true }] };
        await load();
        eq(view(), "ways");
        has("Sign in to ALICE Lumière", "Continue with Google", "No account yet?", "Create an account", "Sign in another way");
        hasNot("Fingerprint", "Name and password", "invitation");  // two ways first, the rest behind one line
        eq(doc.documentElement.attrs["data-mode"], "light");
        $("address").value = "ada@example.com";
        await press("mail");
        eq(sent("email"), [{ link: "LINK", lang: "en", email: "ada@example.com" }]);
        eq(view(), "code");
        has("Enter the code from your e-mail", "We sent a 6-digit code to ada@example.com .", "look in your spam folder", "Send again in 30 s");
        if (!$("again").disabled) throw new Error("a new code can be asked for at once");
        $("digits").value = "111 111";
        await press("code");
        eq(view(), "code");
        has("That code isn't right.");
        eq($("digits").value, "");
        $("digits").value = "222222";
        await press("code");
        eq(view(), "create");
        has("Open your new account?", "There is no ALICE account for ada@example.com yet.", "You can delete your account any time.");
        hasNot("That code isn't right.");
        await press("create");
        eq(view(), "done");
        has("You're signed in", "You can go back to ALICE and close this tab.");
        hasNot("ABCD-EFGH");
        eq(went, []);
        await tick(500);
        eq(went, [DONE.back]);  // it goes back by itself
        await tick(9000);
        hasNot("ABCD-EFGH", "ALICE didn't open?");  // ALICE came for it, so nobody has to type anything
        """)


def test_the_code_to_type_shows_only_when_alice_does_not_come():
    run("""
        answers.open = { ...OPEN, next: "create", address: "ada@example.com" };
        answers.create = { ...DONE, back: "alice://linked?link=LINK&code=ABCDEFGH" };
        await load();
        await press("create");
        await tick(4000);
        eq(went, ["alice://linked?link=LINK&code=ABCDEFGH"]);
        hasNot("ABCD-EFGH");
        await tick(1000);
        has("ALICE didn't open?", "Open ALICE", "type this code in ALICE:", "ABCD-EFGH", "If you didn't start this sign-in, close this page.");
        eq($("back").href, "alice://linked?link=LINK&code=ABCDEFGH");
        answers.picked = { picked: true };  // they typed it
        await tick(2100);
        has("You're signed in");
        hasNot("ABCD-EFGH");
        const n = sent("picked").length;
        await tick(60000);
        eq(sent("picked").length, n);
        """)
    run("""
        answers.open = { ...OPEN, ...DONE, back: "" };
        await load();
        has("Type this code in ALICE:", "ABCD-EFGH");
        hasNot("Open ALICE");
        await tick(5000);
        eq(went, []);
        """)
    run("""
        answers.open = { ...OPEN, ...DONE, again: true };  // back from "127.0.0.1 refused to connect"
        await load();
        await tick(5000);
        eq(went, []);  // not into the same wall again
        has("ALICE didn't open?", "ABCD-EFGH");
        """)
    run("""
        answers.open = { ...OPEN, next: "picked" };
        await load();
        has("You're signed in");
        await tick(9000);
        eq(sent("picked"), []);
        """)


def test_a_new_code_can_be_asked_for_after_half_a_minute_and_another_address_given():
    run("""
        answers.open = { ...OPEN, next: "code", address: "ada@example.com" };  // loaded again, or back from Google
        answers["email/again"] = { next: "code", address: "ada@example.com", note: "Few codes can be sent today. If none comes, sign in another way, or try again tomorrow." };
        await load();
        has("ada@example.com");
        await tick(29000);
        has("Send again in 1 s");
        await tick(1100);
        has("Send it again");
        await press("again");
        eq(sent("email/again"), [{ link: "LINK", lang: "en" }]);
        has("Send again in 30 s", "Few codes can be sent today.");
        [...$("v-code").all()].find((n) => n.dataset.to === "ways").fire("click");
        eq(view(), "ways");
        """)


def test_google_leaves_the_page_and_what_it_found_is_shown_on_the_way_back():
    run("""
        answers.open = { ...OPEN, logo: "/account/google-logo", next: "create", address: "ada@gmail.com" };
        answers.google = { url: "https://accounts.google.com/o/oauth2/v2/auth?x=1" };
        await load();
        eq(view(), "create");  // back from Google: nobody yet
        has("ada@gmail.com");
        await back("create");
        eq([$("logo").src, $("logo").hidden], ["/account/google-logo", false]);
        await press("google");
        eq(went, ["https://accounts.google.com/o/oauth2/v2/auth?x=1"]);
        """)
    run("""
        answers.open = { ...OPEN, error: "Google didn't confirm who you are. Try again, or sign in another way." };
        await load();
        eq(view(), "ways");
        has("Google didn't confirm who you are");
        eq($("logo").hidden, true);
        """)


def test_a_passkey_signs_in_but_opens_no_account():
    run("""
        passkeys({ id: "cred" });
        answers.open = OPEN;
        answers.passkey = { publicKey: { challenge: "ch" } };
        answers["passkey/finish"] = { next: [[400, { error: "This passkey isn't known here." }], DONE] };
        await load();
        await press("to-other");
        eq(view(), "other");
        has("These only open an account you already have.");
        await press("passkey");
        eq(sent("passkey/finish"), [{ link: "LINK", lang: "en", challenge: "ch", credential: { id: "cred" } }]);
        eq(view(), "other");
        has("This passkey isn't known here.");
        await press("passkey");
        eq(view(), "done");
        eq(sent("passkey/new"), []);
        """)
    run("""
        passkeys(null);  // the person closed the browser's window
        answers.open = OPEN;
        answers.passkey = { publicKey: { challenge: "ch" } };
        await load();
        await press("to-other");
        await press("passkey");
        has("That wasn't confirmed");
        if ($("passkey").disabled) throw new Error("it can't be tried again");
        """)


def test_the_browser_offers_a_saved_passkey_in_the_address_field():
    run("""
        passkeys({ id: "cred" }, true);
        answers.open = OPEN;
        answers.passkey = { publicKey: { challenge: "ch" } };
        answers["passkey/finish"] = DONE;
        await load();
        await flush();
        const asked = calls.find((c) => c[0] === "browser get")[1];
        eq(asked.mediation, "conditional");
        eq($("address").attrs.autocomplete, "username webauthn");
        eq(view(), "done");
        """)
    run("""
        passkeys(null, true);  // nothing saved, or not chosen: nobody hears of it
        answers.open = OPEN;
        answers.passkey = { publicKey: { challenge: "ch" } };
        await load();
        eq(view(), "ways");
        eq($("say").hidden, true);
        """)
    run("""
        passkeys({ id: "cred" }, true);
        answers.open = { ...OPEN, mode: "add" };  // adding makes a passkey, it doesn't use one
        await load();
        eq(sent("passkey"), []);
        """)


def test_a_browser_or_a_server_without_passkeys_doesnt_offer_them():
    run("""
        answers.open = OPEN;
        await load();
        if (!$("passkey").hidden || !$("new-passkey").hidden) throw new Error("passkeys are offered");
        """)


def test_until_mail_and_google_are_set_up_the_page_asks_first_whether_there_is_an_account():
    run("""
        passkeys({ id: "x" });
        answers.open = { ...OPEN, passkey: false, google: false, email: false, signup: "soon" };
        answers.password = { next: [[401, { error: "The name, password or code is wrong." }], DONE] };
        await load();
        eq(view(), "start");
        has("need an ALICE account", "Create an account", "Sign in");
        await press("to-password");
        eq(view(), "password");
        has("Sign in to ALICE Lumière", "No account yet?", "Create an account");
        hasNot("Continue with Google", "Fingerprint");
        $("user").value = "ada"; $("secret").value = "correct horse battery";
        await press("login");
        eq(view(), "otp");
        has("If you never made one, create it first.");  // said to everyone: the server isn't asked whether the name exists
        eq(sent("password"), []);
        $("otp").value = "123456";
        await press("second");
        eq(sent("password"), [{ link: "LINK", lang: "en", name: "ada", password: "correct horse battery", totp_code: "123456" }]);
        eq(view(), "password");
        has("The name, password or code is wrong.");
        eq($("otp").value, "");
        await press("login");
        await press("second");
        eq(view(), "done");
        """)


def test_an_invitation_opens_an_account_with_a_password():
    run("""
        answers.open = { ...OPEN, google: false, email: false, passkey: false, signup: "soon", invites: true };
        answers.invite = { next: [[400, { error: "That invitation isn't right, or it was already used.", code: "invite" }], { next: "new" }] };
        answers.totp = { text: "ABCD EFGH", uri: "otpauth://x", modules: ["101", "010", "101"] };
        answers["password/new"] = { next: [[400, { error: "That name is taken." }], DONE] };
        await load();
        await press("join");
        eq(view(), "invite");
        has("Create an account", "an account opens with an invitation code");
        await press("invite-back");
        eq(view(), "start");
        await press("join");
        $("ticket").value = "AAAA-BBBB-CCCC";
        await press("invite");
        has("That invitation isn't right");
        await press("invite");
        eq(sent("invite")[1], { link: "LINK", lang: "en", code: "AAAA-BBBB-CCCC" });
        eq(view(), "new");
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


def test_creating_an_account_uses_what_the_server_has():
    run("""
        answers.open = OPEN;
        await load();
        has("Sign in to ALICE Lumière", "No account yet?");
        hasNot("invitation");
        const join = [...$("v-ways").all()].find((n) => "join" in n.dataset);
        join.fire("click");
        eq(view(), "ways");
        has("Create an account", "With Google, or with a code we send to your e-mail.", "If this address has an account already");
        hasNot("No account yet?", "Sign in another way");
        await press("have");
        has("Sign in to ALICE Lumière", "No account yet?");
        join.fire("click");
        await press("to-invite");
        eq(view(), "invite");
        await press("invite-back");
        has("With Google, or with a code");
        """)
    run("""
        answers.open = { ...OPEN, signup: "closed" };  // an invitation opens an account there too
        await load();
        [...$("v-ways").all()].find((n) => "join" in n.dataset).fire("click");
        eq(view(), "invite");
        """)
    run("""
        answers.open = { ...OPEN, google: false, email: false, signup: "full" };
        await load();
        await press("join");
        eq(view(), "full");
        has("No room for new accounts");
        await press("full-back");
        eq(view(), "start");
        """)
    run("""
        passkeys({ id: "cred" });
        answers.open = { ...OPEN, google: false, email: false, signup: "soon" };
        answers.passkey = { publicKey: { challenge: "ch" } };
        answers["passkey/finish"] = DONE;
        await load();
        await press("to-password");
        await press("login-passkey");
        eq(view(), "done");
        """)


def test_adding_a_way_and_confirming_make_no_account():
    run("""
        passkeys({ id: "cred" });
        answers.open = { ...OPEN, mode: "add", invites: true };
        answers["passkey/new"] = { publicKey: { challenge: "ch" } };
        answers["passkey/new/finish"] = DONE;
        await load();
        has("Another way to sign in", "Choose what you want to add to your account.");
        hasNot("No account yet?", "Create an account");
        await press("to-other");
        hasNot("These only open", "invitation");
        await press("password");
        eq(view(), "newpass");
        await back("newpass");
        eq(view(), "other");
        await press("passkey");  // made, not used
        eq(sent("passkey"), []);
        eq(sent("passkey/new").length, 1);
        eq(view(), "done");
        has("Done");
        """)
    run("""
        answers.open = { ...OPEN, mode: "add", google: false, email: false };
        await load();
        eq(view(), "other");
        eq($("other-back").hidden, true);
        """)
    run("""
        answers.open = { ...OPEN, mode: "confirm" };
        await load();
        has("Is it you?", "so that nobody else who has your device can do this");
        hasNot("No account yet?", "Create an account");
        await press("to-other");
        await press("password");
        eq(view(), "password");
        """)


def test_what_ends_the_page_is_said_and_leaves_no_form():
    for code, error, title in (
        ("gone", "x", "This page ran out"),
        ("tries", "x", "Too many wrong codes"),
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
        answers.email = { next: "code", address: "a@b.co" };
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
        answers.open = { ...OPEN, signup: "full", notice: true };
        await load();
        eq(view(), "ways");
        has("Sign in to ALICE Lumière", "What does the server keep?");
        [...$("v-ways").all()].find((n) => "join" in n.dataset).fire("click");
        has("No room for new accounts", "you can still sign in");
        """)


def test_the_page_never_puts_the_servers_words_in_as_html():
    src = (STATIC / "account-page.js").read_text(encoding="utf-8")
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|console\.", src)
    html = (STATIC / "account.html").read_text(encoding="utf-8")
    ids = set(re.findall(r'id="([\w-]+)"', html))
    assert {i for i in re.findall(r'\$\("([\w-]+)"\)', src)} <= ids
    assert {"v-" + v for v in re.findall(r'show\("(\w+)"', src)} | {"v-" + v for v in re.findall(r'data-to="(\w+)"', html)} <= ids


def test_in_a_browser_the_mail_is_only_the_first_of_two_steps():
    run("""
        passkeys({ id: "x" });
        const WEB = { ...DONE, code: "", back: "https://app.example/signin/return?code=C&state=S" };
        answers.open = { ...OPEN, web: true };
        answers.email = { next: "code", address: "ada@example.com" };
        answers["email/code"] = { next: "second", ways: { passkey: true, password: false, backup: true } };
        answers.passkey = { publicKey: { challenge: "c" } };
        answers["passkey/finish"] = WEB;
        await load();
        $("address").value = "ada@example.com";
        await press("mail");
        $("digits").value = "123456";
        await press("code");
        eq(view(), "second");
        has("One more step", "your e-mail alone isn't enough", "Fingerprint, face or screen lock", "I have a backup code");
        hasNot("Name and password");
        answers.backup = { next: [[400, { error: "That code isn't right, or it was already used.", code: "code" }], { next: "renew" }] };
        await press("second-backup");
        eq(view(), "backup");
        $("spare-code").value = "AAAAA-BBBBB";
        await press("spare");
        has("That code isn't right, or it was already used.");
        eq($("spare-code").value, "");
        await back("backup");
        eq(view(), "second");
        await press("second-backup");
        $("spare-code").value = "CCCCC-DDDDD";
        await press("spare");
        eq(sent("backup").map((x) => x.code), ["AAAAA-BBBBB", "CCCCC-DDDDD"]);
        eq(view(), "new");
        has("Add your fingerprint again?", "Not now");
        hasNot("With a name and a password");
        answers.later = WEB;
        await press("later");
        eq(view(), "done");
        await tick(500);
        eq(went, [WEB.back]);
        """)


def test_an_account_made_in_a_browser_gets_its_second_step_and_its_codes_first():
    run("""
        passkeys({ id: "x" });
        answers.open = { ...OPEN, web: true, next: "create", address: "ada@example.com" };
        answers.create = { next: "new" };
        answers["passkey/new"] = { publicKey: { challenge: "c" } };
        answers["passkey/new/finish"] = { next: "codes", codes: ["AAAAA-22222", "BBBBB-33333"] };
        answers.codes = { ...DONE, code: "", back: "https://app.example/signin/return?code=C&state=S" };
        await load();
        await press("create");
        eq(view(), "new");
        has("Add your fingerprint too", "nobody who gets into your mailbox", "With a name and a password");
        hasNot("Not now");
        await press("new-passkey");
        eq(view(), "codes");
        has("Save your backup codes", "AAAAA-22222", "BBBBB-33333", "Each works once.");
        eq(went, []);  // not before they are kept
        await press("kept");
        eq(view(), "done");
        """)


def test_the_first_computer_of_an_account_made_in_a_browser_can_also_wait():
    run("""
        passkeys({ id: "x" });
        answers.open = { ...OPEN, web: false, next: "second", ways: { passkey: true, password: false, backup: true } };
        answers.later = DONE;
        await load();
        has("This is the first computer or phone of your account.", "I have none of these");
        await press("second-none");
        eq(view(), "done");
        """)


def test_the_password_as_the_second_step_goes_back_to_the_choice():
    run("""
        answers.open = { ...OPEN, web: true, next: "second", ways: { passkey: false, password: true, backup: false } };
        await load();
        eq(view(), "second");
        hasNot("Fingerprint", "I have a backup code", "I have none of these");
        await press("second-password");
        eq(view(), "password");
        hasNot("No account yet?");
        await back("password");
        eq(view(), "second");
        """)


def test_an_old_browser_is_told_to_update():
    """#1837: scripts it can't read left the page without a button and without a word."""
    page = (STATIC / "account.html").read_text(encoding="utf-8")
    assert page.index("/old-browser.js") < page.index("/i18n.js") < page.index("/account-page.js")  # it has to be there first
    assert re.search(r'<p [^>]*id="old" hidden', page)
    own = (STATIC / "old-browser.js").read_text(encoding="utf-8")
    assert not re.search(r"=>|\b(let|const|class)\b|`|\?\.|\?\?", own)  # words an old browser knows
    script = """
        const on = {}, note = { hidden: true };
        globalThis.window = { addEventListener: (t, f) => { on[t] = f; } };
        globalThis.document = { readyState: "loading", getElementById: (id) => (id === "old" ? note : null),
          addEventListener: (t, f) => { on[t] = f; } };
        %s
        on.error({ message: "Script error." });
        if (on.DOMContentLoaded) throw new Error("another error isn't about the browser's age");
        on.error({ message: "Uncaught SyntaxError: Unexpected token ." });
        on.DOMContentLoaded();
        if (note.hidden) throw new Error("nothing was said");
    """ % own
    r = subprocess.run(["node", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
