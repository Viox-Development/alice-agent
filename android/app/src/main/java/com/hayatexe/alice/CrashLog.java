package com.hayatexe.alice;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;

import java.io.PrintWriter;
import java.io.StringWriter;

/**
 * Crash log: if the app crashes (the QR scanner included, it runs in the same process) the stack trace is kept and
 * shown at the next launch with a "Copy" button. With the phone not connected to a computer there was no other way to
 * see why it crashed ("it crashes every time I tap Scan the QR code", 7 November).
 */
final class CrashLog {
    private static final String PREFS = "alice_crash";
    private static final String KEY = "last";
    private static boolean installed;

    private CrashLog() {}

    /** Install once; it still hands over to the previous handler (Android's "app has stopped" window). */
    static synchronized void install(Context ctx) {
        if (installed) return;
        installed = true;
        Context app = ctx.getApplicationContext();
        Thread.UncaughtExceptionHandler prev = Thread.getDefaultUncaughtExceptionHandler();
        Thread.setDefaultUncaughtExceptionHandler((t, e) -> {
            try {
                StringWriter sw = new StringWriter();
                e.printStackTrace(new PrintWriter(sw));
                String text = "ALICE " + BuildConfigInfo.version(app) + " · Android " + Build.VERSION.RELEASE
                        + " (" + Build.MANUFACTURER + " " + Build.MODEL + ")\n" + sw;
                app.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                        .putString(KEY, text.length() > 6000 ? text.substring(0, 6000) : text).commit();
            } catch (Throwable ignored) {
                // even if the log can't be written, the crash goes on its usual way
            }
            if (prev != null) prev.uncaughtException(t, e);
        });
    }

    /** Show the previous crash, if any (once). */
    static void showIfAny(Activity a) {
        SharedPreferences p = a.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        String text = p.getString(KEY, null);
        if (text == null) return;
        p.edit().remove(KEY).apply();
        new AlertDialog.Builder(a)
                .setTitle(a.getString(R.string.crash_title))
                .setMessage(a.getString(R.string.crash_body) + "\n\n"
                        + (text.length() > 1200 ? text.substring(0, 1200) + "…" : text))
                .setPositiveButton(a.getString(R.string.copy), (d, w) -> {
                    ClipboardManager cm = (ClipboardManager) a.getSystemService(Context.CLIPBOARD_SERVICE);
                    if (cm != null) cm.setPrimaryClip(ClipData.newPlainText(a.getString(R.string.crash_clip), text));
                })
                .setNegativeButton(a.getString(R.string.close), null)
                .show();
    }

    /** The version name (without depending on BuildConfig). */
    static final class BuildConfigInfo {
        static String version(Context c) {
            try {
                return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName;
            } catch (Exception e) {
                return "?";
            }
        }
    }
}
