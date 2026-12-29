package com.hayatexe.alice;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.InputType;
import android.view.Gravity;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.hayatexe.alice.account.AccountClient;
import com.hayatexe.alice.account.AccountCrypto;
import com.hayatexe.alice.account.AccountError;
import com.hayatexe.alice.account.AliceLink;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.text.DateFormat;
import java.util.Date;
import java.util.List;
import java.util.Map;

/**
 * The phone's ALICE account (#1054, #1126). Signing in happens on the server's page in the browser, which comes back here
 * (alice://linked), with a passkey this phone has (Passkeys), or with the QR code a computer shows (alice://join). A new
 * account gets its recovery code here; a phone new to an account waits here until another device lets it in. Then: the cloud
 * and the computers to chat with, letting other devices in, how to sign in, the recovery code, leaving.
 *
 * Other apps can open this screen (its alice:// addresses come from the browser and the camera), so an address alone never
 * does anything: alice://linked must match the sign-in this phone started, alice://join asks first, and alice://approve is
 * only taken from ALICE's own scanner.
 */
public class AccountActivity extends Activity {
    /** A code ALICE's own scanner read on another screen (SetupActivity), handed over inside the app only. */
    static volatile String scanned;
    /** The server to sign in to at once: "Continue with your account" was pressed on another screen (SetupActivity). Inside
     *  the app only, like scanned: another app that opens this screen starts nothing. */
    static volatile String begin;
    /** ... and that sign-in is to use a passkey of this phone's (Passkeys), not the browser. */
    static volatile boolean beginPasskey;

    private static final int REQ_SAVE = 23;
    /** How long the browser has to come back before the code is asked for: the page shows it after about as long. */
    private static final long AWAY_MS = 4_000;

    private interface Job<T> { T run() throws AccountError; }

    private interface Then<T> { void accept(T result); }

    private final Handler ui = new Handler(Looper.getMainLooper());
    private Views v;
    private Scanner scanner;
    private TextView status;
    private int screen;  // counts the screens drawn: an answer for one that is gone is dropped
    private boolean linking;
    private boolean finishing;  // the page's code is being handed in: its state doesn't matter any more
    private boolean resumed;
    private long doneAt;  // when the page was first seen to be done, on the clock that only goes forward; 0: not yet
    private Runnable typeCode;  // shows the field for the page's code, until it has
    private String saving;  // the recovery code while the system asks where its file goes
    private Runnable saved;
    private Runnable afterConfirm;  // what waits for the user to prove once more who they are
    private Runnable here = this::showHome;  // the screen that asked for it: back there first
    private Runnable back;  // where the back button goes from the open screen; null: out

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        CrashLog.install(this);
        v = new Views(this);
        v.page(56);
        scanner = new Scanner(this, this::onScanned, t -> status.setText(t));
        if (!onLink(getIntent())) start();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        onLink(intent);
    }

    @Override
    protected void onDestroy() {
        screen++;
        super.onDestroy();
    }

    @Override
    protected void onResume() {
        super.onResume();
        resumed = true;
        if (linking) lookAtLink();
    }

    @Override
    protected void onPause() {
        resumed = false;
        super.onPause();
    }

    @Override
    public void onBackPressed() {
        if (back == null) { super.onBackPressed(); return; }
        Runnable to = back;
        back = null;
        to.run();
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        scanner.onResult(req, res, data);
        if (req == REQ_SAVE) saveTo(res == RESULT_OK && data != null ? data.getData() : null);
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] results) {
        super.onRequestPermissionsResult(req, perms, results);
        scanner.onPermission(req, results);
    }

    /* ---------------------------------------------------------------- where to begin */
    private void start() {
        String text = scanned, server = begin;
        boolean passkey = beginPasskey;
        scanned = begin = null;
        beginPasskey = false;
        if (text != null) { onScanned(text); return; }
        if (server != null) {
            AccountHome.setLink(this, "", "", "");
            if (!enter()) return;
            if (passkey) passkeySignIn(server);
            else openLink("signin", server);
            return;
        }
        if (!AccountHome.link(this).isEmpty()) showLinking();
        else enter();
    }

    /** The screen the account's state asks for. true: nobody is signed in. */
    private boolean enter() {
        String st = "";
        try {
            if (!AccountHome.server(this).isEmpty() && AccountHome.client(this).signedIn()) st = AccountHome.client(this).state();
        } catch (AccountError ignored) {
            // no account here yet
        }
        if ("pending".equals(st)) showWaiting();
        else if ("approved".equals(st)) showHome();
        else showDoor();
        return !"pending".equals(st) && !"approved".equals(st);
    }

    private void reset(int title) {
        screen++;
        linking = finishing = false;
        typeCode = back = null;
        v.centered = false;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_SECURE);
        v.col.removeAllViews();
        if (title != 0) v.title(title);
        status = v.text("", 14, false, R.color.muted);
        status.setPadding(0, v.dp(14), 0, 0);
        status.setAccessibilityLiveRegion(TextView.ACCESSIBILITY_LIVE_REGION_POLITE);
    }

    /** Do job off the main thread, then hand its result to the screen that asked, or say on it what went wrong. */
    private <T> void work(int saying, Job<T> job, Then<T> then) {
        work(saying, job, then, e -> failed(e, () -> work(saying, job, then)));
    }

    private <T> void work(int saying, Job<T> job, Then<T> then, Then<Exception> wrong) {
        int mine = screen;
        if (saying != 0) status.setText(getString(saying));
        new Thread(() -> {
            T result;
            try {
                result = job.run();
            } catch (AccountError | RuntimeException e) {
                ui.post(() -> { if (mine == screen) wrong.accept(e); });
                return;
            }
            ui.post(() -> { if (mine == screen) then.accept(result); });
        }, "alice-account").start();
    }

    private void failed(Exception e, Runnable again) {
        finishing = false;
        String code = e instanceof AccountError ? ((AccountError) e).code : "";
        if ("confirm".equals(code)) {
            afterConfirm = again;
            confirm();
            return;
        }
        if ("device_keys".equals(code) || "other_account".equals(code)) {  // keys belong to one account: these are spent
            AccountHome.newKeys(this);
            AccountHome.setLink(this, "", "", "");
            showDoor();
        }
        if ("other_account".equals(code)) {  // signed out by AccountClient.join: what was kept goes, as at a sign-out
            PhoneUi.forgetPageData();
            EventService.cancelAlerts(this);
        }
        status.setText(message(this, e));
        if (linking && resumed) lookAtLink();  // the page still has its answer: the code can be typed
    }

    /** What went wrong, in the phone's language where the app knows the case, else as the server says it. */
    static String message(Context c, Exception e) {
        String code = e instanceof AccountError ? ((AccountError) e).code : "";
        switch (code) {
            case "unreachable": return c.getString(R.string.err_unreachable);
            case "old": return c.getString(R.string.err_old);
            case "server_changed": return c.getString(R.string.err_server_changed);
            case "signed_out": return c.getString(R.string.err_signed_out);
            case "tries": return c.getString(R.string.err_tries);
            case "gone": return c.getString(R.string.err_gone);
            case "closed": return c.getString(R.string.err_closed);
            case "full": return c.getString(R.string.err_full);
            case "limit": return c.getString(R.string.err_limit);
            case "code": return c.getString(R.string.err_code);
            case "recovery": return c.getString(R.string.err_recovery);
            case "recovery_other": return c.getString(R.string.err_recovery_other);
            case "fingerprint": return c.getString(R.string.err_fingerprint);
            case "not_waiting": return c.getString(R.string.err_not_waiting);
            case "bad_url": return c.getString(R.string.err_bad_url);
            case "device_keys": return c.getString(R.string.err_new_keys);
            case "other_account": return c.getString(R.string.err_other_account);
            case "wait": return c.getString(R.string.err_wait);
            case "bad_code": return c.getString(R.string.err_bad_qr);
            default:
                String m = e.getMessage();
                return m == null || m.isEmpty() ? e.getClass().getSimpleName() : m;
        }
    }

    private void ask(String title, String text, int yes, Runnable go) {
        Views.ask(this, title, text, yes, go, null);
    }

    private static String day(double seconds) { return DateFormat.getDateInstance(DateFormat.LONG).format(new Date((long) (seconds * 1000))); }

    /* ---------------------------------------------------------------- 1. nobody is signed in */
    private void showDoor() {
        reset(0);
        v.centered = true;
        status.setGravity(Gravity.CENTER_HORIZONTAL);
        v.door(server -> openLink("signin", server), this::passkeySignIn, () -> scanner.scan(R.string.scan_prompt_pc));
        v.col.addView(status);
        v.ownServer(server -> openLink("signin", server));
    }

    /** A server from before the sign-in page: name, password and authenticator here. */
    private void showOldServer(String server) {
        reset(R.string.account_sign_in);
        back = this::showDoor;
        v.para(getString(R.string.err_old));
        EditText name = v.field(getString(R.string.account_name), Views.TEXT);
        EditText password = v.field(getString(R.string.account_password), InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        EditText totp = v.field(getString(R.string.account_totp), InputType.TYPE_CLASS_NUMBER);
        v.button(R.string.account_sign_in, true, x -> {
            String n = name.getText().toString().trim(), pw = password.getText().toString(), code = totp.getText().toString().trim();
            work(R.string.account_signing_in, () -> AccountHome.start(this, server).signIn(n, pw, code), st -> {
                password.setText("");
                signedIn();
            });
        });
        v.col.addView(status);
    }

    /* ---------------------------------------------------------------- 2. the page in the browser */
    /** Open the server's page. mode: "signin", "confirm" or "add" (AccountClient.beginLink). */
    private void openLink(String mode, String server) {
        work(R.string.link_opening, () -> {
            AccountClient a = mode.equals("signin") ? AccountHome.start(this, server) : AccountHome.client(this);
            try {
                AccountClient.Link l = a.beginLink(mode);
                AccountHome.setLink(this, l.id, l.url, mode);
                return l.url;
            } catch (AccountError e) {
                if ("old".equals(e.code) && mode.equals("signin")) return "";
                throw e;
            }
        }, url -> {
            if (url.isEmpty()) { showOldServer(server); return; }
            showLinking();
            browse(url);
        });
    }

    private void browse(String url) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(url)));
        } catch (ActivityNotFoundException e) {
            status.setText(getString(R.string.link_no_browser));
        }
    }

    private void showLinking() {
        reset(R.string.link_title);
        linking = true;
        back = this::leaveLink;
        String mode = AccountHome.linkMode(this);
        v.para(getString(mode.equals("confirm") ? R.string.link_confirm : mode.equals("add") ? R.string.link_add : R.string.link_signin));
        v.button(R.string.link_again, false, x -> browse(AccountHome.linkUrl(this)));
        if (mode.equals("signin")) v.link(R.string.passkey_use, x -> passkeySignIn(AccountHome.server(this)));  // also at an own server
        v.col.addView(status);
        int at = v.col.getChildCount();
        v.link(R.string.cancel, x -> leaveLink());
        doneAt = 0;
        typeCode = () -> {
            typeCode = null;
            Views t = new Views(this);
            t.col = new LinearLayout(this);
            t.col.setOrientation(LinearLayout.VERTICAL);
            t.head(R.string.link_code_label);
            t.para(getString(R.string.link_code_text));
            EditText code = t.field(getString(R.string.link_code_hint), Views.TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS);
            t.button(R.string.go_on, true, x -> {
                String c = code.getText().toString().trim();
                if (!c.isEmpty()) finishLink(c);
            });
            v.col.addView(t.col, at);
        };
    }

    private void leaveLink() {
        AccountHome.setLink(this, "", "", "");
        afterConfirm = null;
        enter();
    }

    /** While this screen is open and the browser hasn't come back with its answer: where the page stands. The code is asked
     *  for only when the page is done and the way back didn't work, as the page itself does it. */
    private void lookAtLink() {
        int mine = screen;
        String link = AccountHome.link(this);
        ui.removeCallbacks(look);
        new Thread(() -> {
            String now = "", code = "";
            try {
                now = AccountHome.client(this).linkState(link);
            } catch (AccountError e) {
                code = e.code;  // no connection: tried again; the page keeps its answer meanwhile
            } catch (RuntimeException ignored) {
                // tried again
            }
            String st = now, wrong = code;
            ui.post(() -> {
                if (mine != screen || !linking || finishing || !link.equals(AccountHome.link(this))) return;
                if ("gone".equals(wrong)) {  // ten minutes over, or too many wrong codes on the page
                    leaveLink();
                    status.setText(getString(R.string.err_gone));
                    return;
                }
                long clock = SystemClock.elapsedRealtime();
                if ("done".equals(st) && doneAt == 0) doneAt = clock;
                if (doneAt != 0 && clock - doneAt >= AWAY_MS && typeCode != null) typeCode.run();
                if (resumed) ui.postDelayed(look, 1500);
            });
        }, "alice-account-link").start();
    }

    private final Runnable look = () -> { if (resumed && linking && !finishing) lookAtLink(); };

    private void finishLink(String code) {
        String link = AccountHome.link(this), mode = AccountHome.linkMode(this);
        finishing = true;
        work(R.string.account_signing_in, () -> AccountHome.client(this).finishLink(link, code), added -> {
            AccountHome.setLink(this, "", "", "");
            Runnable next = afterConfirm;
            afterConfirm = null;
            if (mode.equals("signin")) signedIn();
            else if (mode.equals("add")) showManage();
            else {
                here.run();
                if (next != null) next.run();
            }
        });
    }

    /* ---------------------------------------------------------------- ... or a passkey of this phone's, without the browser */
    private void passkeySignIn(String server) {
        passkey(() -> AccountHome.start(this, server), false, () -> {
            AccountHome.setLink(this, "", "", "");
            signedIn();
        }, () -> openLink("signin", server), () -> status.setText(getString(R.string.passkey_stopped)));
    }

    /** Prove once more who holds the phone, for what waits in afterConfirm: with a passkey when the phone has one, else on
     *  the page in the browser. Someone who closes the sheet is asked before the browser opens. */
    private void confirm() {
        Runnable page = () -> openLink("confirm", AccountHome.server(this));
        passkey(() -> AccountHome.client(this), true, () -> {
            status.setText("");
            Runnable next = afterConfirm;
            afterConfirm = null;
            if (next != null) next.run();
        }, page, () -> {
            status.setText("");
            Views.ask(this, getString(R.string.link_title), getString(R.string.link_confirm), R.string.go_on, page, () -> afterConfirm = null);
        });
    }

    /** One sign-in with a passkey: the server's question, the system's sheet, the server's check. done: the phone is signed
     *  in. page: the browser is the way after all. stopped: the user closed the sheet. */
    private void passkey(Job<AccountClient> who, boolean onlyHere, Runnable done, Runnable page, Runnable stopped) {
        Then<Exception> wrong = e -> {
            if (PasskeyEnd.browser(e)) page.run();
            else failed(e, null);
        };
        work(R.string.passkey_asking, () -> who.run().passkeyQuestion(false), question -> {
            int mine = screen;
            Passkeys.use(this, question, onlyHere, ui::post, answer -> {
                if (mine != screen) return;
                work(R.string.account_signing_in, () -> AccountHome.client(this).passkeySignIn(answer), st -> done.run(), wrong);
            }, end -> {
                if (mine != screen) return;
                if (end == PasskeyEnd.STOPPED) stopped.run();
                else page.run();
            });
        }, wrong);
    }

    /** Give the account a passkey of this phone's. Only shortly after a sign-in: the server asks for one first ("confirm"). */
    private void passkeyAdd() {
        Runnable page = () -> openLink("add", "");
        Then<Exception> wrong = e -> {
            if (PasskeyEnd.browser(e)) page.run();
            else failed(e, this::passkeyAdd);
        };
        work(R.string.passkey_asking, () -> AccountHome.client(this).passkeyQuestion(true), question -> {
            int mine = screen;
            Passkeys.make(this, question, ui::post, answer -> {
                if (mine != screen) return;
                work(R.string.connecting, () -> {
                    AccountHome.client(this).passkeyAdd(answer);
                    return true;
                }, ok -> {
                    showManage();
                    status.setText(getString(R.string.passkey_added));
                }, wrong);
            }, end -> {
                if (mine != screen) return;
                if (end == PasskeyEnd.BROWSER) page.run();
                else status.setText(getString(end == PasskeyEnd.THERE ? R.string.passkey_there : R.string.passkey_stopped));
            });
        }, wrong);
    }

    /** An alice:// address from the browser or the phone's camera. false: there was none. */
    private boolean onLink(Intent i) {
        AliceLink l = i != null && Intent.ACTION_VIEW.equals(i.getAction()) ? AliceLink.parse(i.getDataString()) : null;
        if (l == null) return false;
        i.setData(null);  // once: not again when the screen is made anew
        if (l.what.equals("linked")) {
            if (!l.link.equals(AccountHome.link(this))) {  // no sign-in was started here, or another one: it disturbs none
                if (!linking) enter();
                return true;
            }
            if (!linking) showLinking();
            finishLink(l.code);
            return true;
        }
        if (l.what.equals("join")) {
            enter();
            ask(getString(R.string.join_title), getString(R.string.join_text, Uri.parse(l.server).getHost()), R.string.go_on, () -> join(l));
            return true;
        }
        return false;
    }

    /* ---------------------------------------------------------------- a QR code, read by ALICE's own scanner */
    private void onScanned(String text) {
        if (status == null) enter();
        AliceLink l = AliceLink.parse(text);
        if (l == null) { status.setText(getString(R.string.err_bad_qr)); return; }
        if (l.what.equals("approve")) letIn(l);
        else if (l.what.equals("join") && l.server.equals(Prefs.DEFAULT_SERVER)) join(l);
        else if (l.what.equals("join")) {
            ask(getString(R.string.join_title), getString(R.string.join_text, Uri.parse(l.server).getHost()), R.string.go_on, () -> join(l));
        } else status.setText(getString(R.string.err_bad_qr));
    }

    private void join(AliceLink l) {
        boolean in = false;
        try {
            in = !AccountHome.server(this).isEmpty() && "approved".equals(AccountHome.client(this).state()) && AccountHome.client(this).signedIn();
        } catch (AccountError ignored) {
            // nobody is signed in
        }
        if (in) { status.setText(getString(R.string.join_already)); return; }
        AccountHome.setLink(this, "", "", "");
        work(R.string.account_signing_in, () -> AccountHome.start(this, l.server).join(l), st -> showJoining());
    }

    /** The computer whose code was scanned asks its user now; nothing is left to do on the phone. */
    private void showJoining() {
        reset(R.string.joining_title);
        v.para(getString(R.string.joining_text));
        v.col.addView(status);
        v.link(R.string.joining_other, x -> showWaiting());
        status.setText(getString(R.string.account_waiting));
        watch(System.currentTimeMillis() + 270_000, this::showWaiting);
    }

    /** This phone was let in. */
    private void showAdded() {
        reset(0);
        back = this::showHome;
        v.centered = true;
        status.setGravity(Gravity.CENTER_HORIZONTAL);
        v.face();
        v.title(R.string.added_title);
        v.para(getString(R.string.added_text));
        v.button(R.string.added_open, true, x -> {
            AccountHome.chooseCloud(this);
            openApp();
        });
        v.col.addView(status);
    }

    private void letIn(AliceLink l) {
        if (!AccountHome.signedIn(this)) { status.setText(getString(R.string.err_sign_in_first)); return; }
        String[] account = {""};
        work(R.string.letin_looking, () -> {
            account[0] = AccountHome.client(this).logState().fingerprint();
            return AccountHome.client(this).waiting(l);
        }, w -> {
            status.setText("");
            String kind = getString(w.kind.equals("phone") ? R.string.kind_phone : R.string.kind_computer);
            ask(getString(R.string.letin_title, w.name.isEmpty() ? kind : w.name), getString(R.string.letin_text, kind, w.fingerprint, account[0]),
                    R.string.letin_yes, () -> work(R.string.letin_doing, () -> {
                        AccountHome.client(this).approve(w, l.code);
                        return true;
                    }, ok -> status.setText(getString(R.string.letin_done, w.name))));
        });
    }

    /* ---------------------------------------------------------------- 3. signed in: finish what is missing */
    private void signedIn() {
        String st;
        try {
            st = AccountHome.client(this).state();
        } catch (AccountError e) {
            showDoor();
            status.setText(message(this, e));
            return;
        }
        if (!"approved".equals(st)) { showWaiting(); return; }
        reset(R.string.setup_doing);
        v.col.addView(status);
        work(R.string.setup_doing_text, () -> {
            String code = AccountHome.client(this).setUp();
            if (!code.isEmpty()) AccountHome.setRecoveryUnseen(this, true);
            return code;
        }, code -> {
            if (code.isEmpty()) showHome();
            else showRecovery(code, this::showReady);
        });
    }

    /** The recovery code, shown once: nothing here keeps it. Until it is saved, copied or written down the way on is shut,
     *  and leaving the screen another way makes the account say that the code is missing. */
    private void showRecovery(String code, Runnable next) {
        reset(R.string.recovery_keep);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);  // not in screenshots or the recent apps' pictures
        v.para(getString(R.string.recovery_text));
        v.secret(code);
        Button[] go = new Button[1];
        Runnable kept = () -> {
            go[0].setEnabled(true);
            go[0].setAlpha(1f);
        };
        v.button(R.string.recovery_save, true, x -> {
            saving = code;
            saved = kept;
            Intent i = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE).setType("text/plain")
                    .putExtra(Intent.EXTRA_TITLE, getString(R.string.recovery_file));
            try {
                startActivityForResult(i, REQ_SAVE);
            } catch (ActivityNotFoundException e) {
                saveTo(null);
            }
        });
        v.button(R.string.copy, false, x -> {
            if (!Views.copySecret(this, code)) return;
            status.setText(getString(R.string.recovery_copied));
            kept.run();
        });
        v.link(R.string.recovery_paper, x -> {
            status.setText(getString(R.string.recovery_paper_ok));
            kept.run();
        });
        v.note(R.string.recovery_then);
        go[0] = v.button(R.string.go_on, false, x -> {
            AccountHome.setRecoveryUnseen(this, false);
            next.run();
        });
        go[0].setEnabled(false);
        go[0].setAlpha(.45f);
        v.col.addView(status);
    }

    /** Write the recovery code into the file the user just chose. null: they chose none, or the phone has no place for one. */
    private void saveTo(Uri file) {
        String code = saving;
        Runnable kept = saved;
        saving = null;
        saved = null;
        if (file == null) return;
        if (code == null) {  // Android closed the app meanwhile, and the code went with it: the file is empty
            status.setText(getString(R.string.recovery_not_saved));
            return;
        }
        byte[] text = getString(R.string.recovery_file_text, code).getBytes(StandardCharsets.UTF_8);
        work(R.string.recovery_saving, () -> {
            try (OutputStream out = getContentResolver().openOutputStream(file, "wt")) {
                if (out == null) throw new IOException("no stream");
                out.write(text);
            } catch (IOException | SecurityException e) {
                throw new AccountError(getString(R.string.recovery_not_saved));
            }
            return true;
        }, ok -> {
            status.setText(getString(R.string.recovery_saved));
            if (kept != null) kept.run();
        });
    }

    /** A new account made on the phone: the cloud answers once a model is chosen on the computer. */
    private void showReady() {
        reset(0);
        back = this::showHome;
        v.centered = true;
        status.setGravity(Gravity.CENTER_HORIZONTAL);
        v.face();
        v.title(R.string.ready_title);
        v.para(getString(R.string.ready_text));
        v.centered = false;
        v.head(R.string.ready_how);
        v.para(getString(R.string.ready_steps));
        v.button(R.string.go_on, true, x -> showHome());
        v.col.addView(status);
    }

    /* ---------------------------------------------------------------- 4. waiting to be let in */
    private void showWaiting() {
        reset(R.string.waiting_title);
        v.para(getString(R.string.waiting_text));
        v.button(R.string.door_scan, true, x -> scanner.scan(R.string.scan_prompt_pc));
        v.note(R.string.waiting_where);
        v.head(R.string.waiting_other);
        v.para(getString(R.string.waiting_other_text));
        LinearLayout picture = new LinearLayout(this);
        picture.setOrientation(LinearLayout.VERTICAL);
        v.col.addView(picture);
        v.para(getString(R.string.waiting_type_text)).setPadding(0, v.dp(18), 0, 0);
        v.label(R.string.account_code);
        TextView shownCode = v.big("…");
        v.label(R.string.account_phone_fingerprint);
        TextView shownFp = v.big("…");
        v.label(R.string.account_fingerprint);
        TextView account = v.big("…");
        v.para(getString(R.string.waiting_account_help));
        v.col.addView(status);
        LinearLayout none = new LinearLayout(this);
        none.setOrientation(LinearLayout.VERTICAL);
        TextView[] more = new TextView[1];
        more[0] = v.link(R.string.waiting_none, x -> {
            more[0].setVisibility(TextView.GONE);
            Views n = new Views(this);
            n.col = none;
            n.head(R.string.waiting_none);
            n.para(getString(R.string.waiting_none_text));
            EditText rc = n.field(getString(R.string.recovery_title), Views.TEXT | InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS);
            n.button(R.string.recover_go, false, y -> work(R.string.account_signing_in, () -> {
                AccountHome.client(this).recover(rc.getText().toString());
                return true;
            }, ok -> showAdded()));
            n.link(R.string.over_link, y -> showStartOver());
        });
        v.col.addView(none);
        v.link(R.string.account_sign_out, x -> signOut());
        fingerprint(account);
        showCode(picture, shownCode, shownFp);
    }

    /** The waiting phone's code and its picture. A new one takes their place only: what is typed below stays. */
    private void showCode(LinearLayout picture, TextView shownCode, TextView shownFp) {
        work(R.string.account_waiting, () -> AccountHome.client(this).approvalCode(), c -> {
            shownCode.setText(c);
            try {
                AccountClient a = AccountHome.client(this);
                shownFp.setText(AccountCrypto.fingerprint(a.keys.publicKeys));
                picture.removeAllViews();
                Views q = new Views(this);
                q.col = picture;
                q.qr(a.approvalText(c), R.string.waiting_qr);
            } catch (AccountError e) {
                status.setText(message(this, e));
            }
            watch(System.currentTimeMillis() + 270_000, () -> showCode(picture, shownCode, shownFp));
        });
    }

    /** Looks every few seconds whether the phone was let in; after the code ran out, a new one. */
    private void watch(long until, Runnable newCode) {
        int mine = screen;
        ui.postDelayed(() -> {
            if (mine != screen) return;
            if (System.currentTimeMillis() > until) { newCode.run(); return; }
            new Thread(() -> {
                String st = "";
                Exception wrong = null;
                try {
                    st = AccountHome.client(this).refreshState();
                } catch (AccountError | RuntimeException e) {
                    wrong = e;
                }
                String now = st;
                Exception e = wrong;
                ui.post(() -> {
                    if (mine != screen) return;
                    if ("approved".equals(now)) { showAdded(); return; }
                    if (e instanceof AccountError && ((AccountError) e).status == 401) { showDoor(); status.setText(message(this, e)); return; }
                    status.setText(e == null ? getString(R.string.account_waiting) : message(this, e));
                    watch(until, newCode);
                });
            }, "alice-account-waiting").start();
        }, 3000);
    }

    private void showStartOver() {
        reset(R.string.over_title);
        back = this::showWaiting;
        v.para(getString(R.string.over_text));
        v.col.addView(status);
        work(0, () -> AccountHome.client(this).accountInfo(), info -> {
            if (info.optBoolean("old")) { status.setText(getString(R.string.server_old)); return; }
            JSONObject r = info.optJSONObject("reset");
            boolean mine = r != null && AccountHome.deviceId(this).equals(r.optString("device"));
            if (!mine) {
                v.button(R.string.over_ask, false, x -> work(R.string.connecting, () -> AccountHome.client(this).askReset(), at -> showStartOver()));
                return;
            }
            double at = r.optDouble("at");
            if (at * 1000 > System.currentTimeMillis()) {
                status.setText(getString(R.string.over_when, day(at)));
            } else {
                status.setText(getString(R.string.over_ready));
                v.button(R.string.over_go, false, x -> ask(getString(R.string.over_title), getString(R.string.over_sure), R.string.over_go,
                        () -> work(R.string.setup_doing_text, () -> {
                            String code = AccountHome.client(this).startOver();
                            AccountHome.setRecoveryUnseen(this, true);
                            return code;
                        }, code -> showRecovery(code, this::showReady))));
            }
            v.button(R.string.over_stop, false, x -> work(R.string.connecting, () -> {
                AccountHome.client(this).stopReset();
                return true;
            }, ok -> showWaiting()));
        });
    }

    /* ---------------------------------------------------------------- 5. in: what to chat with */
    /** Everything the home screen asks the server for, read in one go. */
    private static final class Home {
        boolean reachable = true, ready, askMail;
        List<AccountClient.Computer> pcs;
        Map<String, String> names;
        JSONObject info;
    }

    private void showHome() {
        reset(R.string.home_title);
        here = this::showHome;
        if (AccountHome.pc(this).isEmpty()) AccountHome.chooseCloud(this);  // the cloud works with every computer off
        int top = v.col.getChildCount();
        if (AccountHome.recoveryUnseen(this)) {
            v.para(getString(R.string.recovery_missing));
            v.button(R.string.recovery_new, false, x -> newRecovery());
        }
        v.head(R.string.account_cloud);
        TextView cloud = v.para(getString(R.string.cloud_looking));
        v.button(R.string.cloud_open, true, x -> {
            AccountHome.chooseCloud(this);
            openApp();
        });
        v.button(R.string.home_letin, false, x -> scanner.scan(R.string.scan_prompt_device));
        v.note(R.string.home_letin_text);
        v.head(R.string.home_pcs);
        TextView pcsText = v.para(getString(R.string.connecting));
        int at = v.col.getChildCount();
        v.col.addView(status);
        v.link(R.string.home_manage, x -> showManage());
        work(0, () -> {
            AccountClient a = AccountHome.client(this);
            Home h = new Home();
            h.info = a.accountInfo();
            h.pcs = a.computers();
            h.names = a.deviceNames();
            try {
                h.ready = a.cloudReady();
            } catch (AccountError e) {
                h.reachable = false;
            }
            JSONObject ways = h.info.optJSONObject("ways");
            JSONArray ids = ways == null ? null : ways.optJSONArray("identities");
            if (ids != null && ids.length() == 0 && !AccountHome.mailLater(this)) {
                try {
                    JSONObject s = a.serverInfo();
                    h.askMail = s.optBoolean("email") || s.optBoolean("google");
                } catch (AccountError ignored) {
                    // asked the next time this screen opens
                }
            }
            if (!h.info.optBoolean("old")) {
                try {
                    a.giveAgain();
                } catch (AccountError ignored) {
                    // tried again the next time this screen opens
                }
            }
            return h;
        }, h -> {
            if (h.info.has("vaults") && !h.info.optBoolean("vaults")) { signedIn(); return; }  // setting it up stopped halfway
            if (h.info.optBoolean("old")) status.setText(getString(R.string.server_old));
            cloud.setText(getString(!h.reachable ? R.string.cloud_down : h.ready ? R.string.cloud_ready : R.string.cloud_no_model));
            pcsText.setText(getString(h.pcs.isEmpty() ? R.string.account_no_pc : R.string.account_pc_help));
            Views p = new Views(this);
            p.col = new LinearLayout(this);
            p.col.setOrientation(LinearLayout.VERTICAL);
            for (AccountClient.Computer pc : h.pcs) {
                String n = h.names.containsKey(pc.id) ? h.names.get(pc.id) : pc.id;
                p.button(n + " · " + getString(pc.online ? R.string.account_pc_online : R.string.account_pc_offline), false, x -> {
                    AccountHome.choosePc(this, pc.id);
                    openApp();
                });
            }
            v.col.addView(p.col, at);
            if (h.askMail) v.col.addView(mailCard(), top);
            JSONObject r = h.info.optJSONObject("reset");
            if (r != null) {
                status.setText(getString(R.string.over_other, day(r.optDouble("at"))));
                v.button(R.string.over_stop, true, x -> work(R.string.connecting, () -> {
                    AccountHome.client(this).stopReset();
                    return true;
                }, ok -> showHome()));
            }
        });
    }

    /** For an account from before there were addresses: with one, Google or a mailed code signs in to it too. Asked once. */
    private LinearLayout mailCard() {
        Views m = new Views(this);
        m.col = new LinearLayout(this);
        m.col.setOrientation(LinearLayout.VERTICAL);
        m.head(R.string.mail_title);
        m.para(getString(R.string.mail_text));
        m.button(R.string.mail_add, true, x -> openLink("add", ""));
        LinearLayout card = m.col;
        m.link(R.string.later, x -> {
            AccountHome.setMailLater(this);
            card.setVisibility(LinearLayout.GONE);
        });
        return card;
    }

    /* ---------------------------------------------------------------- 6. the account itself */
    private void showManage() {
        reset(R.string.manage_title);
        back = this::showHome;
        here = this::showManage;
        v.head(R.string.ways_title);
        TextView waysText = v.para(getString(R.string.ways_text));
        int at = v.col.getChildCount();
        TextView passkey = v.button(R.string.passkey_add, false, x -> passkeyAdd());
        TextView add = v.button(R.string.ways_add, false, x -> openLink("add", ""));
        v.head(R.string.recovery_title);
        v.para(getString(R.string.recovery_lost));
        v.button(R.string.recovery_new, false, x -> ask(getString(R.string.recovery_new), getString(R.string.recovery_new_text), R.string.go_on, this::newRecovery));
        v.head(R.string.account_fingerprint);
        TextView fp = v.big("…");
        v.para(getString(R.string.account_fingerprint_help));
        v.head(R.string.leave_title);
        TextView space = v.para("");
        v.button(R.string.account_sign_out, false, x -> ask(getString(R.string.account_sign_out), getString(R.string.sign_out_text), R.string.account_sign_out, this::signOut));
        TextView delete = v.button(R.string.delete_button, false, x -> ask(getString(R.string.delete_title), getString(R.string.delete_text), R.string.delete_yes,
                () -> work(R.string.connecting, () -> {
                    AccountHome.client(this).deleteAccount();
                    AccountHome.signOut(this);
                    return true;
                }, ok -> {
                    showDoor();
                    status.setText(getString(R.string.delete_done));
                })));
        v.col.addView(status);
        work(0, () -> AccountHome.client(this).accountInfo(), info -> {
            if (info.optBoolean("old")) {
                waysText.setText(getString(R.string.server_old));
                passkey.setVisibility(TextView.GONE);
                add.setVisibility(TextView.GONE);
                delete.setVisibility(TextView.GONE);
                return;
            }
            Views w = new Views(this);
            w.col = new LinearLayout(this);
            w.col.setOrientation(LinearLayout.VERTICAL);
            JSONObject ways = info.optJSONObject("ways");
            if (ways != null) {
                JSONArray ids = ways.optJSONArray("identities"), keys = ways.optJSONArray("passkeys");
                for (int i = 0; ids != null && i < ids.length(); i++) {
                    JSONObject o = ids.optJSONObject(i);
                    way(w, (o.optString("kind").equals("google") ? "Google" : getString(R.string.way_email)) + " · " + o.optString("hint"), o.optString("kind"), o.optString("id"));
                }
                for (int i = 0; keys != null && i < keys.length(); i++) way(w, getString(R.string.way_passkey), "passkey", keys.optJSONObject(i).optString("id"));
                if (ways.optBoolean("password")) way(w, getString(R.string.way_password) + " · " + ways.optString("name"), "password", "");
            }
            v.col.addView(w.col, at);
            JSONObject u = info.optJSONObject("usage");
            if (u != null) {
                space.setText(getString(R.string.space_used, android.text.format.Formatter.formatShortFileSize(this, u.optLong("bytes")),
                        android.text.format.Formatter.formatShortFileSize(this, u.optLong("most_bytes"))));
            }
        });
        fingerprint(fp);
    }

    private void fingerprint(TextView into) {
        int mine = screen;
        new Thread(() -> {
            try {
                String f = AccountHome.client(this).logState().fingerprint();
                ui.post(() -> { if (mine == screen) into.setText(f); });
            } catch (AccountError | RuntimeException ignored) {
                // the screen already says what is wrong
            }
        }, "alice-account-fingerprint").start();
    }

    private void way(Views w, String name, String kind, String id) {
        TextView t = w.text(name, 16, false, R.color.text);
        t.setPadding(0, v.dp(14), 0, 0);
        w.col.addView(t);
        TextView gone = w.link(R.string.remove, x -> ask(getString(R.string.way_remove, name), getString(R.string.way_remove_text), R.string.remove,
                () -> work(R.string.connecting, () -> {
                    AccountHome.client(this).removeWay(kind, id);
                    return true;
                }, ok -> showManage())));
        gone.setContentDescription(getString(R.string.way_remove, name));
    }

    private void newRecovery() {
        work(R.string.connecting, () -> {
            String code = AccountHome.client(this).newRecoveryCode();
            AccountHome.setRecoveryUnseen(this, true);
            return code;
        }, code -> showRecovery(code, here));
    }

    private void signOut() {
        work(R.string.connecting, () -> {
            AccountHome.signOut(this);
            return true;
        }, ok -> showDoor());
    }

    private void openApp() {
        EventService.start(this);
        Intent i = new Intent(this, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK | Intent.FLAG_ACTIVITY_NEW_TASK);
        startActivity(i);
        finish();
    }
}
