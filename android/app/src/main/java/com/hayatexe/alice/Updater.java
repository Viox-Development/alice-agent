package com.hayatexe.alice;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.provider.Settings;
import android.util.Log;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.FileWriter;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * Self-update from GitHub Releases (#1214): works with the PC off or out of reach. The app reads the latest published
 * release (GitHub's releases/latest never returns a draft or a pre-release), compares its versionCode
 * (ALICE.apk.json) with its own, downloads ALICE.apk straight from GitHub, checks its SHA-256 against the release's
 * checksum (ALICE.apk.sha256, and GitHub's own digest when given) and installs it with Android's package installer.
 *
 * It looks on start and once a day (the background service asks too), or when the user taps Update. A failure is kept
 * with its reason and shown once; the next automatic look is a day later, never a loop. Every step is written to
 * update.log in the app's files and to logcat (tag AliceUpdate). The page follows along through AliceNative
 * (updateState, and window.aliceUpdate on every change). The decisions are in UpdateFlow (unit tested).
 */
final class Updater {
    static final int ID_UPDATE = 3;
    static final String TAG = "AliceUpdate";
    private static final int TRIES = 4;
    private static final String PREFS = "alice-update";
    private static volatile boolean busy;

    /** What the update is doing now, for the page: one object, replaced on each step. */
    private static volatile JSONObject state = new JSONObject();
    /** MainActivity hands this the page's callback (window.aliceUpdate). */
    static volatile java.util.function.Consumer<String> listener;

    private Updater() {}

    static long versionCode(Context c) {
        try {
            PackageInfo p = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            return Build.VERSION.SDK_INT >= 28 ? p.getLongVersionCode() : p.versionCode;
        } catch (Exception e) {
            return 0;
        }
    }

    static String versionName(Context c) {
        return MainActivity.BuildConfigVersion.name(c);
    }

    private static SharedPreferences sp(Context c) {
        return c.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    /**
     * Look for an update in the background. interactive: the user tapped Update (now, and install what is found);
     * otherwise only when a day has passed since the last automatic look.
     */
    static void check(Context c, boolean interactive) {
        Context app = c.getApplicationContext();
        if (app.getResources().getBoolean(R.bool.from_play)) {  // Google Play updates it: a tap on Update opens its page there
            if (interactive) openPlay(app);
            return;
        }
        synchronized (Updater.class) {  // two taps, or a tap and the daily look, never start two
            long now = System.currentTimeMillis();
            UpdateFlow.Next next = UpdateFlow.next(interactive, busy, sp(app).getLong("out_at", 0), alive(app),
                    !sp(app).getString("out_ask", "").isEmpty(), now);
            if (next == UpdateFlow.Next.WAIT) {
                if (interactive) toast(app, app.getString(R.string.update_under_way));
                return;
            }
            if (next == UpdateFlow.Next.SHOW_AGAIN && showAgain(app)) return;
            if (!interactive && !UpdateFlow.due(now, sp(app).getLong("last_auto", 0))) return;
            if (!interactive) sp(app).edit().putLong("last_auto", now).apply();
            busy = true;
        }
        new Thread(() -> {
            try {
                run(app, interactive);
            } catch (Exception e) {
                fail(app, e, interactive);
            } finally {
                busy = false;
            }
        }, "alice-update").start();
    }

    // ---- the install that Android has: kept in the preferences, as the app may be closed while Android asks
    private static int out(Context c) { return sp(c).getInt("out_id", -1); }

    /** Does Android still have the install that was handed over? */
    private static boolean alive(Context c) {
        int id = out(c);
        try {
            return id >= 0 && c.getPackageManager().getPackageInstaller().getSessionInfo(id) != null;
        } catch (RuntimeException e) {
            return false;
        }
    }

    /** Is this answer about the install that is out? An older one that was given up answers too. */
    static boolean mine(Context c, int id) { return id >= 0 && id == out(c); }

    private static void forget(Context c) {
        sp(c).edit().remove("out_id").remove("out_at").remove("out_ask").apply();
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(ID_UPDATE);  // its "tap to install" leads nowhere now
    }

    /** Give up every install of this app's that never ended: Android keeps them, with the whole file, for days. */
    private static void giveUpOld(Context c) {
        forget(c);  // first: giving one up is answered with "cancelled", which is nothing to tell the user
        PackageInstaller pi = c.getPackageManager().getPackageInstaller();
        for (PackageInstaller.SessionInfo s : pi.getMySessions()) {
            try {
                pi.abandonSession(s.getSessionId());
                log(c, "gave up an unfinished install (" + s.getSessionId() + ")");
            } catch (RuntimeException e) {
                log(c, "could not give up install " + s.getSessionId() + ": " + e.getMessage());
            }
        }
    }

    /** Android waits for the user: its question is kept, shown now if ALICE is in front, else behind a notification. */
    static void asking(Context c, Intent confirm) {
        sp(c).edit().putString("out_ask", confirm.toUri(Intent.URI_INTENT_SCHEME)).apply();
        String latest = sp(c).getString("out_name", "");
        set(c, "waiting", null, "latest", latest);
        if (open(c, confirm)) return;
        notify(c, c.getString(R.string.update_waiting_title), c.getString(R.string.update_waiting_body), confirm);
    }

    private static boolean showAgain(Context c) {
        try {
            Intent confirm = Intent.parseUri(sp(c).getString("out_ask", ""), Intent.URI_INTENT_SCHEME);
            log(c, "showing Android's question again");
            set(c, "waiting", null, "latest", sp(c).getString("out_name", ""));
            return open(c, confirm);
        } catch (Exception e) {
            return false;  // not to be read any more: the update starts over
        }
    }

    private static boolean open(Context c, Intent confirm) {
        if (!MainActivity.visible) return false;
        try {
            c.startActivity(confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
            return true;
        } catch (RuntimeException e) {
            return false;
        }
    }

    /** Android has answered: nothing is out any more. */
    static void ended(Context c) { forget(c); }

    private static void openPlay(Context c) {
        String id = "details?id=" + c.getPackageName();
        for (String at : new String[]{"market://" + id, "https://play.google.com/store/apps/" + id}) {
            try {
                c.startActivity(new Intent(Intent.ACTION_VIEW, android.net.Uri.parse(at)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                return;
            } catch (android.content.ActivityNotFoundException ignored) { }
        }
    }

    /** The page's view of the update (AliceNative.updateState). */
    static String stateJson(Context c) {
        JSONObject s = state;
        try {
            if (c.getResources().getBoolean(R.bool.from_play)) {
                return new JSONObject().put("state", "store").put("current", versionName(c)).put("current_code", versionCode(c))
                        .put("part", "app").toString();
            }
            if (s.length() == 0) {
                s = new JSONObject().put("state", "idle");
                String err = sp(c).getString("last_error", "");
                if (!sp(c).getString("out_ask", "").isEmpty() && alive(c)) {  // asked before the app was closed
                    s.put("state", "waiting").put("latest", sp(c).getString("out_name", ""));
                } else if (!err.isEmpty()) s.put("state", "failed").put("error", err).put("latest", sp(c).getString("last_target", ""));
            }
            s.put("current", versionName(c)).put("current_code", versionCode(c)).put("part", "app")
                    .put("checked_at", sp(c).getLong("checked_at", 0));
        } catch (Exception ignored) { }
        return s.toString();
    }

    private static void set(Context c, String step, UpdateFlow.Release r, Object... kv) {
        try {
            JSONObject s = new JSONObject().put("state", step);
            if (r != null) s.put("latest", r.version).put("size", r.size).put("notes", r.notesUrl);
            for (int i = 0; i + 1 < kv.length; i += 2) s.put(String.valueOf(kv[i]), kv[i + 1]);
            state = s;
            java.util.function.Consumer<String> l = listener;
            if (l != null) l.accept(stateJson(c));
        } catch (Exception ignored) { }
    }

    private static void run(Context c, boolean interactive) throws Exception {
        long localCode = versionCode(c);
        String localName = versionName(c);
        log(c, "check (" + (interactive ? "tapped" : "automatic") + "): app " + localName + " (" + localCode + ")");
        set(c, "checking", null);
        JSONObject latest = new JSONObject(get(UpdateFlow.LATEST, "application/vnd.github+json", 20000));
        UpdateFlow.Release r = UpdateFlow.release(latest);
        sp(c).edit().putLong("checked_at", System.currentTimeMillis()).apply();
        long remoteCode = 0;
        String infoSha = "";
        String infoText = r.infoUrl.isEmpty() ? "" : UpdateFlow.optional(() -> get(r.infoUrl, null, 20000));
        if (!infoText.isEmpty()) {
            JSONObject info = new JSONObject(infoText);
            remoteCode = info.optLong("version_code", 0);
            infoSha = info.optString("sha256", "");
        }
        log(c, "latest release " + r.tag + ": apk " + r.size + " bytes, versionCode " + remoteCode);
        if (!UpdateFlow.newer(localCode, localName, remoteCode, r.version)) {
            log(c, "up to date");
            sp(c).edit().remove("last_error").remove("last_target").apply();
            set(c, "current", r);
            if (interactive) toast(c, c.getString(R.string.update_current, localName));
            return;
        }
        set(c, "available", r);
        String sum = r.sumUrl.isEmpty() ? "" : UpdateFlow.sumOf(UpdateFlow.optional(() -> get(r.sumUrl, null, 20000)));
        String sha = UpdateFlow.expectedSha(sum, infoSha, r.digest);
        if (!c.getPackageManager().canRequestPackageInstalls()) {
            log(c, "install permission missing: asking for \"install unknown apps\"");
            Intent s = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + c.getPackageName()));
            s.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            set(c, "permission", r, "error", c.getString(R.string.update_permission));
            if (interactive && MainActivity.visible) c.startActivity(s);
            else notify(c, c.getString(R.string.update_available, r.version), c.getString(R.string.update_permission), s);
            return;
        }
        File apk = download(c, r, sha);
        log(c, "checksum ok (" + sha.substring(0, 12) + "…), installing");
        set(c, "installing", r);
        install(c, apk, r.version);
    }

    private static void fail(Context c, Exception e, boolean interactive) {
        UpdateFlow.Reason why = UpdateFlow.reason(e);
        String text = text(c, why, e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage());
        log(c, "failed: " + why + " (" + e + ")");
        JSONObject s = state;
        String target = s.optString("latest", "");
        sp(c).edit().putString("last_error", text).putString("last_target", target).apply();
        try {
            state = new JSONObject(s.toString()).put("state", "failed").put("error", text).put("reason", why.name());
        } catch (Exception ignored) { }
        java.util.function.Consumer<String> l = listener;
        if (l != null) l.accept(stateJson(c));
        if (interactive) toast(c, c.getString(R.string.update_failed, text));
    }

    /** The installer's answer (UpdateReceiver): a failure is kept and shown like any other. */
    static void installFailed(Context c, String text) {
        log(c, "install failed: " + text);
        sp(c).edit().putString("last_error", text).apply();
        try {
            state = new JSONObject(state.toString()).put("state", "failed").put("error", text);
        } catch (Exception ignored) { }
        java.util.function.Consumer<String> l = listener;
        if (l != null) l.accept(stateJson(c));
    }

    /** The new version runs (BootReceiver: MY_PACKAGE_REPLACED): the old error no longer applies. */
    static void installed(Context c) {
        log(c, "running " + versionName(c) + " (" + versionCode(c) + ")");
        sp(c).edit().remove("last_error").remove("last_target").apply();
        clearDownloads(c);
        giveUpOld(c);
    }

    private static HttpURLConnection open(String url, int readMs) throws IOException {
        HttpURLConnection h = (HttpURLConnection) new URL(url).openConnection();
        h.setConnectTimeout(15000);
        h.setReadTimeout(readMs);
        h.setInstanceFollowRedirects(true);  // release assets redirect to GitHub's file host (https to https)
        h.setRequestProperty("User-Agent", "ALICE-Android");
        return h;
    }

    private static String get(String url, String accept, int readMs) throws IOException {
        HttpURLConnection h = open(url, readMs);
        if (accept != null) h.setRequestProperty("Accept", accept);
        try {
            int code = h.getResponseCode();
            if (code != 200) throw new UpdateFlow.HttpError(code);
            try (InputStream in = h.getInputStream()) {
                ByteArrayOutputStream b = new ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) {
                    b.write(buf, 0, n);
                    if (b.size() > 4 * 1024 * 1024) throw new IOException("answer too large");
                }
                return b.toString("UTF-8");
            }
        } finally {
            h.disconnect();
        }
    }

    /** If the user tapped Update, tell them the result (from a background thread). */
    static void toast(Context c, String text) {
        new android.os.Handler(android.os.Looper.getMainLooper())
                .post(() -> android.widget.Toast.makeText(c, text, android.widget.Toast.LENGTH_LONG).show());
    }

    static String text(Context c, UpdateFlow.Reason r, String raw) {
        switch (r) {
            case UNREACHABLE: return c.getString(R.string.update_err_unreachable);
            case TIMEOUT: return c.getString(R.string.update_err_timeout);
            case NO_RELEASE: return c.getString(R.string.update_err_no_release);
            case NO_APP: return c.getString(R.string.update_err_no_app);
            case NO_SUM: return c.getString(R.string.update_err_no_sum);
            case CORRUPT: return c.getString(R.string.update_err_corrupt);
            case STORAGE: return c.getString(R.string.update_err_storage);
            case SIGNER: return c.getString(R.string.update_conflict_body);
            case RATE_LIMIT: return c.getString(R.string.update_err_rate_limit);
            case NETWORK: return c.getString(R.string.update_err_network);
            default: return c.getString(R.string.update_err_other, raw);
        }
    }

    /**
     * Download with resume: a broken connection continues where it stopped (Range) after a short wait, a few times
     * within this one attempt; then the attempt fails with its reason.
     */
    private static File download(Context c, UpdateFlow.Release r, String sha) throws Exception {
        // Named after the checksum, so a half-downloaded older version is never continued into this one.
        File out = new File(c.getCacheDir(), "update-" + sha.substring(0, 16) + ".apk");
        File[] old = c.getCacheDir().listFiles((d, n) -> n.startsWith("update") && n.endsWith(".apk"));
        if (old != null) for (File f : old) if (!f.equals(out)) //noinspection ResultOfMethodCallIgnored
            f.delete();
        boolean restarted = false;
        IOException last = null;
        for (int i = 0; i < TRIES; i++) {
            if (i > 0) {
                log(c, "download try " + (i + 1) + " after: " + last);
                Thread.sleep(UpdateFlow.backoffMs(i - 1));
            }
            try {
                log(c, "downloading " + r.apkUrl + (out.length() > 0 ? " from byte " + out.length() : ""));
                fetch(c, r, out);
                set(c, "verifying", r, "progress", 1.0);
                if (sha.equals(sha256(out))) return out;
                //noinspection ResultOfMethodCallIgnored
                out.delete();
                log(c, "checksum mismatch");
                if (restarted) throw new UpdateFlow.BadHash();
                restarted = true;  // a resumed file can mix two uploads: once more from zero
                last = new UpdateFlow.BadHash();
            } catch (UpdateFlow.HttpError e) {
                if (e.code == 404) throw new UpdateFlow.Failure(UpdateFlow.Reason.NO_APP, r.tag + ": " + e.getMessage());
                if (!UpdateFlow.retryable(e)) throw e;
                last = e;
            } catch (IOException e) {
                if (!UpdateFlow.retryable(e)) throw e;
                last = e;
            }
        }
        throw last != null ? last : new UpdateFlow.BadHash();
    }

    private static void fetch(Context c, UpdateFlow.Release r, File out) throws IOException {
        long have = out.length();  // 0 when there is no file yet
        HttpURLConnection h = open(r.apkUrl, 60000);
        String range = UpdateFlow.range(have);
        if (range != null) h.setRequestProperty("Range", range);
        try {
            int code = h.getResponseCode();
            long keep = UpdateFlow.keep(code, have);
            if (keep == UpdateFlow.DONE) return;
            if (keep == UpdateFlow.FAIL) throw new UpdateFlow.HttpError(code);
            long total = r.size > 0 ? r.size : keep + Math.max(0, h.getContentLengthLong());
            long done = keep, shown = 0;
            try (InputStream in = h.getInputStream(); OutputStream o = new FileOutputStream(out, keep > 0)) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) {
                    o.write(buf, 0, n);
                    done += n;
                    if (total > 0 && done - shown > total / 50) {
                        shown = done;
                        set(c, "downloading", r, "progress", Math.min(1.0, done / (double) total), "done", done);
                    }
                }
            }
        } finally {
            h.disconnect();
        }
    }

    private static String sha256(File f) throws Exception {
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (InputStream in = new FileInputStream(f)) {
            byte[] buf = new byte[65536];
            int n;
            while ((n = in.read(buf)) > 0) md.update(buf, 0, n);
        }
        StringBuilder hex = new StringBuilder();
        for (byte b : md.digest()) hex.append(String.format("%02x", b));
        return hex.toString();
    }

    /** Remove downloaded APKs: after an install, or when Android said the file was damaged. */
    static void clearDownloads(Context c) {
        File[] old = c.getCacheDir().listFiles((d, n) -> n.startsWith("update") && n.endsWith(".apk"));
        if (old != null) for (File f : old) //noinspection ResultOfMethodCallIgnored
            f.delete();
    }

    private static void install(Context c, File apk, String version) throws IOException {
        giveUpOld(c);
        PackageInstaller pi = c.getPackageManager().getPackageInstaller();
        PackageInstaller.SessionParams p = new PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL);
        p.setAppPackageName(c.getPackageName());
        p.setSize(apk.length());
        if (Build.VERSION.SDK_INT >= 31) p.setRequireUserAction(PackageInstaller.SessionParams.USER_ACTION_NOT_REQUIRED);
        int id = pi.createSession(p);
        try (PackageInstaller.Session s = pi.openSession(id)) {
            try (InputStream in = new FileInputStream(apk); OutputStream o = s.openWrite("alice.apk", 0, apk.length())) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) o.write(buf, 0, n);
                s.fsync(o);
            }
            Intent done = new Intent(c, UpdateReceiver.class);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 31 ? PendingIntent.FLAG_MUTABLE : 0);
            // before it is handed over: the answer can come at once
            sp(c).edit().putInt("out_id", id).putLong("out_at", System.currentTimeMillis()).putString("out_name", version).apply();
            s.commit(PendingIntent.getBroadcast(c, id, done, flags).getIntentSender());
        } catch (IOException | RuntimeException e) {
            giveUpOld(c);  // half written: nobody will finish it
            throw e;
        }
    }

    static void notify(Context c, String title, String body, Intent open) {
        EventService.channels(c);
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        Notification.Builder b = new Notification.Builder(c, EventService.CH_ALERT)
                .setSmallIcon(R.drawable.ic_notify)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new Notification.BigTextStyle().bigText(body))
                .setAutoCancel(true);
        if (open != null) {
            b.setContentIntent(PendingIntent.getActivity(c, ID_UPDATE, open,
                    PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE));
        }
        nm.notify(ID_UPDATE, b.build());
    }

    /** One line per step: logcat, and update.log in the app's files (kept under 64 KB). */
    static void log(Context c, String line) {
        Log.i(TAG, line);
        try {
            File f = new File(c.getFilesDir(), "update.log");
            if (f.length() > 64 * 1024) {
                File prev = new File(c.getFilesDir(), "update.log.1");
                //noinspection ResultOfMethodCallIgnored
                prev.delete();
                if (!f.renameTo(prev)) Log.w(TAG, "update.log could not be moved aside; it goes on growing");
            }
            try (FileWriter w = new FileWriter(f, true)) {
                w.write(new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.ROOT).format(new Date()) + " " + line + "\n");
            }
        } catch (IOException ignored) { }
    }

    /** The last lines of update.log, for the page (More → App → log). */
    static String logTail(Context c) {
        try {
            File f = new File(c.getFilesDir(), "update.log");
            byte[] all = java.nio.file.Files.readAllBytes(f.toPath());
            int from = Math.max(0, all.length - 6000);
            return new String(all, from, all.length - from, "UTF-8");
        } catch (Exception e) {
            return "";
        }
    }
}
