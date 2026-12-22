package com.hayatexe.alice;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Intent;
import android.os.Bundle;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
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

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        CrashLog.install(this);
        v = new Views(this);
        v.page(64);
        scanner = new Scanner(this, this::onScanned, t -> status.setText(t));

        ImageView logo = new ImageView(this);
        logo.setImageResource(R.mipmap.ic_launcher_round);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(v.dp(64), v.dp(64));
        lp.bottomMargin = v.dp(20);
        v.col.addView(logo, lp);
        boolean change = getIntent().getBooleanExtra("change", false), in = AccountHome.signedIn(this);
        v.title(change ? R.string.setup_change : R.string.setup_title);
        v.para(getString(R.string.setup_help));

        v.button(in ? R.string.setup_account : R.string.door_continue, true, x -> startActivity(new Intent(this, AccountActivity.class)));
        v.button(R.string.door_scan, false, x -> scanner.scan());
        v.para(getString(R.string.setup_scan_help)).setPadding(0, v.dp(8), 0, 0);
        status = v.text("", 14, false, R.color.muted);
        status.setPadding(0, v.dp(14), 0, 0);
        status.setAccessibilityLiveRegion(TextView.ACCESSIBILITY_LIVE_REGION_POLITE);
        v.col.addView(status);

        TextView[] more = new TextView[1];
        more[0] = v.link(R.string.setup_wifi, x -> {
            more[0].setVisibility(TextView.GONE);
            wifi();
        });
        if (change && !Prefs.lanUrl(this).isEmpty() && !in) more[0].performClick();
        CrashLog.showIfAny(this);
        String offered = getIntent().getStringExtra(OFFERED);
        if (offered != null) {
            getIntent().removeExtra(OFFERED);
            offer(offered);
        }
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
        v.para(getString(R.string.setup_wifi_help));
        field = v.field("http://192.168.1.24:8765/m?t=…", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        field.setText(Prefs.lanUrl(this));
        v.button(R.string.setup_paste, false, x -> {
            ClipboardManager cm = getSystemService(ClipboardManager.class);
            ClipData c = cm == null ? null : cm.getPrimaryClip();
            if (c != null && c.getItemCount() > 0 && c.getItemAt(0).getText() != null) field.setText(c.getItemAt(0).getText());
        });
        connect = v.button(R.string.setup_connect, true, x -> tryConnect(field.getText().toString()));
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

    /** Try the address: if /api/state answers, save it and open the app. */
    private void tryConnect(String raw) {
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
            try {
                JSONObject st = new JSONObject(Api.get(this, "/api/state"));
                if (st.optString("error").length() > 0) err = st.optString("error");
                host = st.optString("user");
            } catch (Exception e) {
                err = getString(R.string.setup_unreachable, e.getClass().getSimpleName());
            }
            final String fErr = err, fHost = host;
            runOnUiThread(() -> {
                if (connect != null) connect.setEnabled(true);
                if (fErr != null) {
                    status.setText(fErr);
                    if (!before.isEmpty()) Prefs.saveFromUrl(this, before); else Prefs.clear(this);
                    return;
                }
                // Another PC replaced the paired one: its chats kept on the phone go (#1284).
                if (PairedPc.replaced(before, Prefs.lanUrl(this))) PhoneUi.forgetPageData();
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
