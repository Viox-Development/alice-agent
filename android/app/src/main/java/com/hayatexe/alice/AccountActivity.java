package com.hayatexe.alice;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.hayatexe.alice.account.AccountClient;
import com.hayatexe.alice.account.AccountCrypto;
import com.hayatexe.alice.account.AccountError;

import java.util.List;
import java.util.Map;

/**
 * Setup's third way: the ALICE account (#1054, #1126). Sign in, have the computer approve this phone (code and
 * fingerprint, both typed on the computer), compare the account fingerprint, then choose the computer.
 * The password and the authenticator code go to the account server once and are not kept on the phone.
 */
public class AccountActivity extends Activity {
    private final Handler ui = new Handler(Looper.getMainLooper());
    private LinearLayout col;
    private TextView status;
    private volatile boolean waiting;

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        CrashLog.install(this);
        ScrollView sv = new ScrollView(this);
        sv.setBackgroundColor(getColor(R.color.bg));
        sv.setFillViewport(true);
        col = new LinearLayout(this);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(24), dp(56), dp(24), dp(24));
        sv.addView(col);
        setContentView(sv);
        if (AccountHome.ready(this)) {
            showSignedIn();
            return;
        }
        String st = "";
        try {
            if (!AccountHome.server(this).isEmpty() && AccountHome.client(this).signedIn()) st = AccountHome.client(this).state();
        } catch (AccountError ignored) {
            // no account here yet
        }
        if ("pending".equals(st)) showApproval();
        else if ("approved".equals(st)) showAccount();
        else showSignIn();
    }

    @Override
    protected void onDestroy() {
        waiting = false;
        super.onDestroy();
    }

    private void reset(int title) {
        col.removeAllViews();
        TextView h = text(getString(title), 26, true, R.color.text);
        h.setPadding(0, 0, 0, dp(10));
        col.addView(h);
        status = text("", 14, false, R.color.muted);
        status.setPadding(0, dp(14), 0, 0);
    }

    /* ---------------------------------------------------------------- 1. sign in */
    private void showSignIn() {
        reset(R.string.account_title);
        col.addView(text(getString(R.string.account_option_help), 15, false, R.color.muted));
        EditText server = field(getString(R.string.account_server), InputType.TYPE_TEXT_VARIATION_URI);
        server.setText(AccountHome.server(this));
        EditText name = field(getString(R.string.account_name), InputType.TYPE_TEXT_VARIATION_NORMAL);
        EditText password = field(getString(R.string.account_password), InputType.TYPE_TEXT_VARIATION_PASSWORD);
        EditText totp = field(getString(R.string.account_totp), 0);
        totp.setInputType(InputType.TYPE_CLASS_NUMBER);
        Button go = button(getString(R.string.account_sign_in), true);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(52));
        lp.topMargin = dp(20);
        col.addView(go, lp);
        col.addView(status);
        go.setOnClickListener(v -> {
            String url = server.getText().toString().trim();
            String n = name.getText().toString().trim();
            String pw = password.getText().toString();
            String code = totp.getText().toString().trim();
            go.setEnabled(false);
            status.setText(getString(R.string.account_signing_in));
            new Thread(() -> {
                try {
                    AccountClient a = AccountHome.start(this, url);
                    String st = a.signIn(n, pw, code);
                    ui.post(() -> {
                        password.setText("");
                        if ("approved".equals(st)) showAccount();
                        else showApproval();
                    });
                } catch (AccountError | RuntimeException e) {
                    ui.post(() -> {
                        go.setEnabled(true);
                        status.setText(message(e));
                    });
                }
            }, "alice-account-signin").start();
        });
    }

    /* ---------------------------------------------------------------- 2. the computer approves this phone */
    private void showApproval() {
        reset(R.string.account_approve_title);
        col.addView(text(getString(R.string.account_approve_help), 15, false, R.color.muted));
        TextView code = big("…");
        TextView fp = big("…");
        col.addView(label(getString(R.string.account_code)));
        col.addView(code);
        col.addView(label(getString(R.string.account_phone_fingerprint)));
        col.addView(fp);
        col.addView(status);
        status.setText(getString(R.string.account_waiting));
        waiting = true;
        new Thread(() -> {
            try {
                AccountClient a = AccountHome.client(this);
                String f = AccountCrypto.fingerprint(a.keys.publicKeys);
                String c = a.approvalCode();
                ui.post(() -> {
                    code.setText(c);
                    fp.setText(f);
                });
                while (waiting) {
                    Thread.sleep(3000);
                    if ("approved".equals(a.refreshState())) {
                        waiting = false;
                        ui.post(this::showAccount);
                    }
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            } catch (AccountError | RuntimeException e) {
                waiting = false;
                ui.post(() -> status.setText(message(e)));
            }
        }, "alice-account-approval").start();
    }

    /* ---------------------------------------------------------------- 3. account fingerprint and the computer */
    private void showAccount() {
        reset(R.string.account_pick_pc);
        col.addView(label(getString(R.string.account_fingerprint)));
        TextView fp = big("…");
        col.addView(fp);
        col.addView(text(getString(R.string.account_fingerprint_help), 14, false, R.color.muted));
        LinearLayout list = new LinearLayout(this);
        list.setOrientation(LinearLayout.VERTICAL);
        list.setPadding(0, dp(16), 0, 0);
        col.addView(list);
        col.addView(text(getString(R.string.account_pc_help), 13, false, R.color.muted));
        col.addView(status);
        new Thread(() -> {
            try {
                AccountClient a = AccountHome.client(this);
                String f = a.logState().fingerprint();
                List<AccountClient.Computer> pcs = a.computers();
                Map<String, String> names = a.deviceNames();
                ui.post(() -> {
                    fp.setText(f);
                    // The cloud works with every computer off: always offered, and the default when there is no computer.
                    Button cloud = button(getString(R.string.account_cloud), pcs.isEmpty());
                    cloud.setOnClickListener(v -> {
                        AccountHome.chooseCloud(this);
                        openApp();
                    });
                    LinearLayout.LayoutParams cl = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(52));
                    cl.bottomMargin = dp(4);
                    list.addView(cloud, cl);
                    TextView ch = text(getString(R.string.account_cloud_help), 13, false, R.color.muted);
                    ch.setPadding(0, 0, 0, dp(16));
                    list.addView(ch);
                    if (pcs.isEmpty()) {
                        if (AccountHome.pc(this).isEmpty()) AccountHome.chooseCloud(this);
                        status.setText(getString(R.string.account_no_pc) + " " + getString(R.string.account_cloud_default));
                    }
                    for (AccountClient.Computer pc : pcs) {
                        String n = names.containsKey(pc.id) ? names.get(pc.id) : pc.id;
                        Button b = button(n + " · " + getString(pc.online ? R.string.account_pc_online : R.string.account_pc_offline), pc.online);
                        b.setOnClickListener(v -> {
                            AccountHome.choosePc(this, pc.id);
                            openApp();
                        });
                        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(52));
                        lp.bottomMargin = dp(8);
                        list.addView(b, lp);
                    }
                });
            } catch (AccountError | RuntimeException e) {
                ui.post(() -> status.setText(message(e)));
            }
        }, "alice-account-pcs").start();
    }

    /* ---------------------------------------------------------------- signed in already */
    private void showSignedIn() {
        reset(R.string.account_title);
        col.addView(text(getString(R.string.account_signed_in, AccountHome.server(this)), 15, false, R.color.muted));
        col.addView(text(getString(AccountHome.cloud(this) ? R.string.account_chosen_cloud : R.string.account_chosen_pc), 14, false, R.color.muted));
        Button open = button(getString(R.string.account_open), true);
        open.setOnClickListener(v -> openApp());
        Button pick = button(getString(R.string.account_pick_pc), false);
        pick.setOnClickListener(v -> showAccount());
        Button out = button(getString(R.string.account_sign_out), false);
        out.setOnClickListener(v -> {
            out.setEnabled(false);
            new Thread(() -> {
                AccountHome.signOut(this);
                ui.post(this::showSignIn);
            }, "alice-account-signout").start();
        });
        for (Button b : new Button[]{open, pick, out}) {
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, dp(52));
            lp.topMargin = dp(12);
            col.addView(b, lp);
        }
        col.addView(status);
    }

    private void openApp() {
        EventService.start(this);
        Intent i = new Intent(this, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TASK | Intent.FLAG_ACTIVITY_NEW_TASK);
        startActivity(i);
        finish();
    }

    private static String message(Exception e) {
        String m = e.getMessage();
        return m == null || m.isEmpty() ? e.getClass().getSimpleName() : m;
    }

    /* ---------------------------------------------------------------- small view helpers */
    private int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    private TextView text(String s, int sp, boolean bold, int color) {
        TextView t = new TextView(this);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(getColor(color));
        t.setLineSpacing(0, 1.2f);
        if (bold) t.setTypeface(Typeface.create("sans-serif", Typeface.BOLD));
        return t;
    }

    private TextView label(String s) {
        TextView t = text(s, 13, true, R.color.muted);
        t.setPadding(0, dp(18), 0, dp(4));
        return t;
    }

    private TextView big(String s) {
        TextView t = text(s, 22, true, R.color.text);
        t.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        t.setTextIsSelectable(true);
        t.setGravity(Gravity.START);
        return t;
    }

    private EditText field(String hint, int variation) {
        EditText f = new EditText(this);
        f.setHint(hint);
        f.setInputType(InputType.TYPE_CLASS_TEXT | variation);
        f.setSingleLine(true);
        f.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        f.setTextColor(getColor(R.color.text));
        f.setHintTextColor(getColor(R.color.muted));
        f.setPadding(dp(14), dp(12), dp(14), dp(12));
        f.setBackground(round(R.color.card, R.color.line, 14));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        col.addView(f, lp);
        return f;
    }

    private Button button(String s, boolean primary) {
        Button b = new Button(this);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        b.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        b.setStateListAnimator(null);
        b.setTextColor(primary ? 0xFFFFFFFF : getColor(R.color.text));
        b.setBackground(primary ? round(R.color.accent, R.color.accent, 14) : round(R.color.card, R.color.line, 14));
        return b;
    }

    private GradientDrawable round(int fill, int stroke, int radius) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(getColor(fill));
        g.setStroke(dp(1), getColor(stroke));
        g.setCornerRadius(dp(radius));
        return g;
    }
}
