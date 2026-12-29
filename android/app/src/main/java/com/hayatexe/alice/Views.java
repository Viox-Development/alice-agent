package com.hayatexe.alice;

import android.app.Activity;
import android.widget.FrameLayout;
import android.view.WindowInsets;
import android.os.Build;
import android.graphics.Insets;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.graphics.Bitmap;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.os.PersistableBundle;
import android.text.InputType;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import com.google.zxing.BarcodeFormat;
import com.google.zxing.WriterException;
import com.google.zxing.common.BitMatrix;
import com.google.zxing.qrcode.QRCodeWriter;

import java.util.function.Consumer;

/** The pieces the app's own screens are built from (SetupActivity, AccountActivity): one column of texts, fields and buttons. */
final class Views {
    private final Activity a;
    LinearLayout col;
    boolean centered;  // texts in the middle: the screens that say one thing and offer one or two buttons

    Views(Activity a) { this.a = a; }

    /** The scrolling page; its column is empty and ready to be filled. */
    void page(int top) {
        ScrollView sv = new ScrollView(a);
        sv.setBackgroundColor(a.getColor(R.color.bg));
        sv.setFillViewport(true);
        col = new LinearLayout(a);
        col.setOrientation(LinearLayout.VERTICAL);
        col.setPadding(dp(24), dp(top), dp(24), dp(32));
        sv.addView(col);
        a.setContentView(inside(a, sv));
    }

    /** From target 35 on Android draws the app under its bars, the camera's cutout and the keyboard: the view then sits in a
     *  frame that keeps clear of them. Below that the system does it, and the view is used as it is. */
    static View inside(Activity a, View v) {
        if (Build.VERSION.SDK_INT < 35 || a.getApplicationInfo().targetSdkVersion < 35) return v;
        FrameLayout frame = new FrameLayout(a);
        frame.setBackgroundColor(a.getColor(R.color.bg));
        frame.addView(v, new FrameLayout.LayoutParams(FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        frame.setOnApplyWindowInsetsListener((box, all) -> {
            Insets in = all.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
            box.setPadding(in.left, in.top, in.right, in.bottom);
            return WindowInsets.CONSUMED;
        });
        return frame;
    }

    int dp(int v) { return Math.round(v * a.getResources().getDisplayMetrics().density); }

    TextView text(String s, int sp, boolean bold, int color) {
        TextView t = new TextView(a);
        t.setText(s);
        t.setTextSize(TypedValue.COMPLEX_UNIT_SP, sp);
        t.setTextColor(a.getColor(color));
        t.setLineSpacing(0, 1.2f);
        if (bold) t.setTypeface(Typeface.create("sans-serif", Typeface.BOLD));
        if (centered) t.setGravity(Gravity.CENTER_HORIZONTAL);
        return t;
    }

    TextView title(int res) {
        TextView t = text(a.getString(res), 26, false, R.color.text);
        t.setTypeface(Typeface.create("serif", Typeface.NORMAL));  // ALICE's display titles (docs/DESIGN.md)
        t.setPadding(0, 0, 0, dp(10));
        if (android.os.Build.VERSION.SDK_INT >= 28) t.setAccessibilityHeading(true);
        col.addView(t);
        return t;
    }

    TextView para(String s) {
        TextView t = text(s, 15, false, R.color.muted);
        t.setPadding(0, 0, 0, dp(4));
        col.addView(t);
        return t;
    }

    /** The name over a group of lines. */
    TextView head(int res) {
        TextView t = text(a.getString(res), 17, true, R.color.text);
        t.setPadding(0, dp(28), 0, dp(4));
        if (android.os.Build.VERSION.SDK_INT >= 28) t.setAccessibilityHeading(true);
        col.addView(t);
        return t;
    }

    TextView label(int res) {
        TextView t = text(a.getString(res), 13, true, R.color.muted);
        t.setPadding(0, dp(18), 0, dp(4));
        col.addView(t);
        return t;
    }

    /** A question before something happens. No other app may lay a window over the yes. no: null when there is nothing to do. */
    static void ask(Activity a, String title, String text, int yes, Runnable go, Runnable no) {
        AlertDialog d = new AlertDialog.Builder(a).setTitle(title).setMessage(text)
                .setPositiveButton(yes, (x, w) -> go.run())
                .setNegativeButton(R.string.cancel, no == null ? null : (x, w) -> no.run())
                .setOnCancelListener(no == null ? null : x -> no.run())
                .show();
        Button b = d.getButton(AlertDialog.BUTTON_POSITIVE);
        if (b != null) b.setFilterTouchesWhenObscured(true);
    }

    /** A secret code to keep, in a box of its own. It can't be selected: Copy goes through copySecret(). */
    void secret(String code) {
        TextView t = text(code, 17, false, R.color.text);
        t.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        t.setGravity(Gravity.CENTER_HORIZONTAL);
        t.setPadding(dp(14), dp(16), dp(14), dp(16));
        t.setBackground(round(R.color.card, R.color.line));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(16);
        lp.bottomMargin = dp(8);
        col.addView(t, lp);
    }

    /** Copy a secret, marked so that the clipboard doesn't show it. false: this phone has no clipboard to use. */
    static boolean copySecret(Activity a, String code) {
        ClipboardManager cm = a.getSystemService(ClipboardManager.class);
        if (cm == null) return false;
        ClipData c = ClipData.newPlainText(a.getString(R.string.recovery_title), code);
        PersistableBundle p = new PersistableBundle();
        p.putBoolean("android.content.extra.IS_SENSITIVE", true);  // ClipDescription.EXTRA_IS_SENSITIVE, from Android 13
        c.getDescription().setExtras(p);
        cm.setPrimaryClip(c);
        return true;
    }

    /** ALICE's picture over a screen's title. */
    void face() {
        ImageView logo = new ImageView(a);
        logo.setImageResource(R.mipmap.ic_launcher_round);
        logo.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(dp(72), dp(72));
        lp.gravity = Gravity.CENTER_HORIZONTAL;
        lp.topMargin = dp(48);
        lp.bottomMargin = dp(18);
        col.addView(logo, lp);
    }

    /** The first screen, the same wherever nobody is signed in: go on with an account (on whose server), with a passkey of
     *  this phone's, or scan the computer's code. The own server stays behind a quiet line. */
    void door(Consumer<String> go, Consumer<String> passkey, Runnable scan) {
        face();
        title(R.string.setup_title);
        para(a.getString(R.string.door_text));
        button(R.string.door_continue, true, x -> go.accept(Prefs.DEFAULT_SERVER));
        button(R.string.passkey_use, false, x -> passkey.accept(Prefs.DEFAULT_SERVER));
        button(R.string.door_scan, false, x -> scan.run());
        note(R.string.door_scan_help);
    }

    /** The own server's line, after everything else on the first screen. */
    void ownServer(Consumer<String> go) {
        LinearLayout in = new LinearLayout(a);
        in.setOrientation(LinearLayout.VERTICAL);
        TextView[] own = new TextView[1];
        own[0] = link(R.string.door_own_server, x -> {
            own[0].setVisibility(View.GONE);
            LinearLayout page = col;
            col = in;
            para(a.getString(R.string.door_own_help));
            EditText url = field("https://", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
            button(R.string.go_on, false, y -> go.accept(url.getText().toString().trim()));
            col = page;
            url.requestFocus();
        });
        own[0].setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        own[0].setTextColor(a.getColor(R.color.muted));
        col.addView(in);
    }

    /** A small line under a button. */
    TextView note(int res) {
        TextView t = text(a.getString(res), 13, false, R.color.muted);
        t.setPadding(0, dp(10), 0, dp(4));
        col.addView(t);
        return t;
    }

    /** Something to read off the screen: a code, a fingerprint. */
    TextView big(String s) {
        TextView t = text(s, 22, true, R.color.text);
        t.setTypeface(Typeface.MONOSPACE, Typeface.BOLD);
        t.setTextIsSelectable(true);
        col.addView(t);
        return t;
    }

    EditText field(String hint, int inputType) {
        EditText f = new EditText(a);
        f.setHint(hint);
        f.setInputType(inputType);
        f.setSingleLine(true);
        f.setTextSize(TypedValue.COMPLEX_UNIT_SP, 15);
        f.setTextColor(a.getColor(R.color.text));
        f.setHintTextColor(a.getColor(R.color.muted));
        f.setPadding(dp(14), dp(12), dp(14), dp(12));
        f.setMinHeight(dp(48));
        f.setBackground(round(R.color.card, R.color.line));
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        col.addView(f, lp);
        return f;
    }

    static final int TEXT = InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS;

    Button button(int res, boolean primary, View.OnClickListener go) { return button(a.getString(res), primary, go); }

    Button button(String s, boolean primary, View.OnClickListener go) {
        Button b = new Button(a);
        b.setText(s);
        b.setAllCaps(false);
        b.setTextSize(TypedValue.COMPLEX_UNIT_SP, 16);
        b.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        b.setStateListAnimator(null);
        b.setTextColor(primary ? 0xFFFFFFFF : a.getColor(R.color.text));
        b.setBackground(primary ? round(R.color.accent, R.color.accent) : round(R.color.card, R.color.line));
        b.setMinHeight(dp(52));
        b.setFilterTouchesWhenObscured(true);  // no other app may lay a window over a yes
        b.setOnClickListener(go);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = dp(12);
        col.addView(b, lp);
        return b;
    }

    /** A quiet choice: words that act. */
    TextView link(int res, View.OnClickListener go) {
        TextView t = text(a.getString(res), 15, false, R.color.accent);
        t.setPadding(0, dp(14), 0, dp(14));
        t.setFilterTouchesWhenObscured(true);
        t.setOnClickListener(go);
        col.addView(t);
        return t;
    }

    /** text as a QR code, black on white with its quiet border in the dark theme too. */
    void qr(String text, int what) {
        int size = dp(220);
        try {
            BitMatrix m = new QRCodeWriter().encode(text, BarcodeFormat.QR_CODE, size, size);
            int[] px = new int[size * size];
            for (int y = 0; y < size; y++) for (int x = 0; x < size; x++) px[y * size + x] = m.get(x, y) ? 0xFF000000 : 0xFFFFFFFF;
            ImageView v = new ImageView(a);
            v.setImageBitmap(Bitmap.createBitmap(px, size, size, Bitmap.Config.ARGB_8888));
            v.setContentDescription(a.getString(what));
            LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(size, size);
            lp.topMargin = dp(16);
            lp.gravity = Gravity.CENTER_HORIZONTAL;
            col.addView(v, lp);
        } catch (WriterException ignored) {
            // the code and the fingerprint under it say the same
        }
    }

    private GradientDrawable round(int fill, int stroke) {
        GradientDrawable g = new GradientDrawable();
        g.setColor(a.getColor(fill));
        g.setStroke(dp(1), a.getColor(stroke));
        g.setCornerRadius(dp(14));
        return g;
    }
}
