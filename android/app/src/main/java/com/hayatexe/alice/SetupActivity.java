package com.hayatexe.alice;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.os.Bundle;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import com.hayatexe.alice.account.AliceLink;

import org.json.JSONObject;

/**
 * First launch, and "Connection" later: with an ALICE account (AccountActivity), with the QR code a computer shows (its
 * account code, or the address "alice phone" gives on the same Wi-Fi), or by pasting that address. A home address is tried
 * before it is saved.
 */
public class SetupActivity extends Activity {
    /** A pairing address from outside the app (MainActivity.handleLink): used only after a yes. */
    static final String OFFERED = "offered";

    private Views v;
    private Scanner scanner;
    private EditText field;
    private TextView status;
    private Button connect;
    private LinearLayout wifi;  // where the Wi-Fi address is typed, once asked for

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        CrashLog.install(this);
        v = new Views(this);
        v.page(24);
        scanner = new Scanner(this, this::onScanned, t -> status.setText(t));

        boolean change = getIntent().getBooleanExtra("change", false), in = AccountHome.signedIn(this);
        v.centered = true;
        if (in) {
            v.face();
            v.title(R.string.setup_change);
            v.para(getString(R.string.setup_help));
            v.button(R.string.setup_account, true, x -> startActivity(new Intent(this, AccountActivity.class)));
            v.button(R.string.setup_scan, false, x -> scanner.scan(R.string.scan_prompt_wifi));
        } else {
            v.door(this::withAccount, this::withPasskey, () -> scanner.scan(R.string.scan_prompt_pc));
        }
        status = v.text("", 14, false, R.color.muted);
        status.setPadding(0, v.dp(14), 0, 0);
        status.setAccessibilityLiveRegion(TextView.ACCESSIBILITY_LIVE_REGION_POLITE);
        v.col.addView(status);

        TextView[] more = new TextView[1];
        more[0] = v.link(R.string.setup_wifi, x -> {
            more[0].setVisibility(TextView.GONE);
            wifi();
        });
        wifi = new LinearLayout(this);
        wifi.setOrientation(LinearLayout.VERTICAL);
        v.col.addView(wifi);
        if (!in) v.ownServer(this::withAccount);
        if (change && !Prefs.lanUrl(this).isEmpty() && !in) more[0].performClick();
        CrashLog.showIfAny(this);
        String offered = getIntent().getStringExtra(OFFERED);
        if (offered != null) {
            getIntent().removeExtra(OFFERED);
            offer(offered);
        }
    }

    /** Straight on to the browser: the account's own screen would only ask the same once more. */
    private void withAccount(String server) {
        AccountActivity.begin = server;
        startActivity(new Intent(this, AccountActivity.class));
    }

    private void withPasskey(String server) {
        AccountActivity.beginPasskey = true;
        withAccount(server);
    }

    /** A web page or another app asks the phone to use this computer: name it, and what it would replace. */
    private void offer(String raw) {
        String now = Prefs.lan(this);
        String text = getString(R.string.offer_text, Prefs.hostOf(raw));
        if (!now.isEmpty()) text += "\n\n" + getString(R.string.offer_replaces, Prefs.hostOf(Prefs.lanUrl(this)));
        Views.ask(this, getString(R.string.offer_title), text, R.string.setup_connect, () -> tryConnect(raw), () -> {
            if (Prefs.configured(this)) finish();
        });
    }

    /** The same Wi-Fi without an account: the address "alice phone" shows. */
    private void wifi() {
        LinearLayout page = v.col;
        v.col = wifi;
        v.para(getString(R.string.setup_wifi_help));
        field = v.field("http://192.168.1.24:8765/m?t=…", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        field.setText(Prefs.lanUrl(this));
        v.button(R.string.setup_paste, false, x -> {
            ClipboardManager cm = getSystemService(ClipboardManager.class);
            ClipData c = cm == null ? null : cm.getPrimaryClip();
            if (c != null && c.getItemCount() > 0 && c.getItemAt(0).getText() != null) field.setText(c.getItemAt(0).getText());
        });
        connect = v.button(R.string.setup_connect, true, x -> tryConnect(field.getText().toString()));
        v.col = page;
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] results) {
        super.onRequestPermissionsResult(req, perms, results);
        scanner.onPermission(req, results);
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        scanner.onResult(req, res, data);
    }

    /** One scanner for every code of ALICE's: the account's go to its own screen, a home address is tried. */
    private void onScanned(String text) {
        if (AliceLink.parse(text) != null) {
            AccountActivity.scanned = text;
            startActivity(new Intent(this, AccountActivity.class));
            return;
        }
        if (field != null) field.setText(text);
        tryConnect(text);
    }

    private void tryConnect(String raw) { tryConnect(raw, false); }

    /** Try the address: if /api/state answers, save it and open the app. mine: the user said that the older ALICE there,
     *  which can't show that it has the key (Lan), is theirs. */
    private void tryConnect(String raw, boolean mine) {
        String before = Prefs.lanUrl(this);
        if (!Prefs.saveFromUrl(this, raw)) {
            status.setText(getString(R.string.setup_bad_url));
            return;
        }
        if (connect != null) connect.setEnabled(false);
        status.setText(getString(R.string.connecting));
        new Thread(() -> {
            String err = null;
            String host = "";
            boolean old = false;
            try {
                if (mine) Lan.trust(this);
                JSONObject st = new JSONObject(Api.get(this, "/api/state"));
                if (st.optString("error").length() > 0) err = st.optString("error");
                host = st.optString("user");
            } catch (Lan.NotProved e) {
                old = e.why == LanProof.Answer.OLD;
                err = e.why == LanProof.Answer.OTHER ? getString(R.string.lan_other_text, Prefs.hostOf(raw))
                        : getString(R.string.setup_unreachable, Prefs.hostOf(raw));
            } catch (Exception e) {
                err = getString(R.string.setup_unreachable, e.getClass().getSimpleName());
            }
            final String fErr = err, fHost = host;
            final boolean ask = old;
            runOnUiThread(() -> {
                if (connect != null) connect.setEnabled(true);
                if (fErr != null) {
                    status.setText(ask ? "" : fErr);
                    if (!before.isEmpty()) Prefs.saveFromUrl(this, before); else Prefs.clear(this);
                    if (ask && !isFinishing()) Views.ask(this, getString(R.string.lan_old_title),
                            getString(R.string.lan_old_text, Prefs.hostOf(raw)), R.string.setup_connect, () -> tryConnect(raw, true), null);
                    return;
                }
                // Another PC replaced the paired one: its chats kept on the phone go (#1284).
                if (PairedPc.replaced(before, Prefs.lanUrl(this))) {
                    PhoneUi.forgetPageData();
                    EventService.cancelAlerts(this);
                }
                status.setText(fHost.isEmpty() ? getString(R.string.setup_connected) : getString(R.string.setup_connected_host, fHost));
                EventService.start(this);
                Intent i = new Intent(this, MainActivity.class);
                i.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK | Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(i);
                finish();
            });
        }).start();
    }
}
