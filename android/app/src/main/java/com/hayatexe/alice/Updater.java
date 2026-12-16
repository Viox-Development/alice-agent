package com.hayatexe.alice;

import android.app.Notification;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.content.pm.PackageInstaller;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.provider.Settings;
import android.widget.Toast;

import org.json.JSONObject;

import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.security.MessageDigest;

/**
 * Self-update. The computer downloads the latest APK from GitHub and serves it at /api/phone/app.apk
 * (alice/app/phone_apk.py); when the computer has nothing newer (off, away, or its own download failed), the app reads
 * the same android-apk branch from GitHub itself. Now and then the app asks for the version; if it is newer it
 * downloads it (continuing a broken download), checks its checksum (SHA-256) and installs it with Android's package
 * installer. On Android 12 and later the app can update itself without asking; on older versions, or if Android asks,
 * an "Update" confirmation appears. The "Install unknown apps" permission is given once. The decisions are in
 * UpdateFlow (unit tested); this class does the Android and network side.
 */
final class Updater {
    static final int ID_UPDATE = 3;
    private static final long EVERY_MS = 3 * 3600 * 1000L;
    // The computer was asleep or there was no network: try again in 15 minutes, not 3 hours (#461).
    private static final long RETRY_MS = 15 * 60 * 1000L;
    private static final int TRIES = 5;
    private static volatile boolean busy;
    private static volatile long lastCheck;

    private Updater() {}

    static long versionCode(Context c) {
        try {
            PackageInfo p = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            return Build.VERSION.SDK_INT >= 28 ? p.getLongVersionCode() : p.versionCode;
        } catch (Exception e) {
            return 0;
        }
    }

    /** Check in the background. force: ignore the time limit (the user pressed "Update"). */
    static void check(Context c, boolean force) {
        Context app = c.getApplicationContext();
        if (!Prefs.configured(app)) return;
        if (busy) {
            if (force) toast(app, app.getString(R.string.update_busy));
            return;
        }
        long now = System.currentTimeMillis();
        if (!force && now - lastCheck < EVERY_MS) return;
        lastCheck = now;
        busy = true;
        new Thread(() -> {
            try {
                run(app, force);
            } catch (Exception e) {
                // the computer is off or the download stopped halfway: again in 15 minutes
                retryIn(RETRY_MS);
                if (force) toast(app, app.getString(R.string.update_failed, explain(app, e)));
            } finally {
                busy = false;
            }
        }, "alice-update").start();
    }

    private static void retryIn(long ms) {
        lastCheck = System.currentTimeMillis() - EVERY_MS + ms;
    }

    /** A new version somewhere: where it is and how to check it. */
    private static final class Remote {
        long code;
        String name = "";
        String sha256 = "";
        String url;
        String token;  // only for the computer
    }

    private static void run(Context c, boolean interactive) throws Exception {
        long local = versionCode(c);
        // 1. The computer. refresh=1: it first looks for a newer APK on GitHub, then answers (#461), but answers within
        //    ~25 s even when that takes longer ("checking"), so a phone asking through the relay isn't cut off (#1102).
        JSONObject pc = null;
        Exception pcError = null;
        try {
            // Over the ALICE account the APK would have to come through the tunnel: GitHub serves it instead.
            if (Prefs.viaAccount(c)) throw new IOException("away from home: the update comes from GitHub");
            pc = new JSONObject(get(Prefs.base(c) + "/api/phone/app?refresh=1", Prefs.token(c), null, 60000));
        } catch (Exception e) {
            pcError = e;
        }
        Remote fromPc = null;
        if (pc != null && pc.optLong("version_code", 0) > 0) {
            fromPc = new Remote();
            fromPc.code = pc.optLong("version_code", 0);
            fromPc.name = pc.optString("version_name");
            fromPc.sha256 = pc.optString("sha256");
            fromPc.url = Prefs.base(c) + "/api/phone/app.apk";
            fromPc.token = Prefs.token(c);
        }
        // 2. GitHub itself, when the computer has nothing newer: it is off, away, or its own download failed.
        Remote fromGitHub = fromPc != null && fromPc.code > local ? null : github();
        UpdateFlow.Source src = UpdateFlow.pick(local, fromPc != null ? fromPc.code : 0, fromGitHub != null ? fromGitHub.code : 0);
        if (src == UpdateFlow.Source.NONE) {
            if (pc != null && pc.optBoolean("checking")) retryIn(2 * 60 * 1000L);  // the computer is still downloading it
            if (interactive) toast(c, upToDate(c, pc, pcError, fromGitHub));
            return;
        }
        Remote pick = src == UpdateFlow.Source.PC ? fromPc : fromGitHub;
        if (!c.getPackageManager().canRequestPackageInstalls()) {
            Intent s = new Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:" + c.getPackageName()));
            s.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (interactive && MainActivity.visible) c.startActivity(s);
            else notify(c, c.getString(R.string.update_available, pick.name), c.getString(R.string.update_permission), s);
            return;
        }
        if (interactive) toast(c, c.getString(R.string.update_downloading, pick.name));
        File apk;
        try {
            apk = download(c, pick);
        } catch (IOException e) {
            // The computer's copy didn't come through (the relay dropped it, the computer slept): the same version
            // is on GitHub, so try there before giving up.
            Remote other = src == UpdateFlow.Source.PC ? github() : null;
            if (other == null || other.code <= local) throw e;
            apk = download(c, other);
        }
        if (interactive) toast(c, c.getString(R.string.update_installing));
        install(c, apk);
    }

    /** What a tap on "Update" says when there is nothing to install. */
    private static String upToDate(Context c, JSONObject pc, Exception pcError, Remote github) {
        if (pc != null && pc.optBoolean("checking")) return c.getString(R.string.update_pc_busy);
        if (pc == null && github == null) return c.getString(R.string.update_failed, explain(c, pcError));
        String name = pc != null && !pc.optString("version_name").isEmpty() ? pc.optString("version_name")
                : github != null ? github.name : "";
        String current = c.getString(R.string.update_current, name);
        // The computer couldn't look and GitHub didn't answer either: say why, so "up to date" isn't taken on trust.
        UpdateFlow.Reason r = pc != null ? UpdateFlow.pcReason(pc.optString("error_code", null)) : null;
        if (r != null && github == null) return current + ". " + c.getString(R.string.update_check_failed, text(c, r, ""));
        return current;
    }

    /** The newest APK on GitHub (the android-apk branch the release workflow fills), or null when GitHub can't say. */
    private static Remote github() {
        try {
            String ref = UpdateFlow.BRANCH;
            try {
                String sha = get(UpdateFlow.commitUrl(), null, "application/vnd.github.sha", 15000).trim();
                if (UpdateFlow.isCommit(sha)) ref = sha;
            } catch (IOException ignored) {
                // rate limited or blocked: the branch name works too
            }
            long now = System.currentTimeMillis();
            JSONObject j = new JSONObject(get(UpdateFlow.rawUrl(ref, "version.json", now), null, null, 15000));
            Remote r = new Remote();
            r.code = j.optLong("version_code", 0);
            r.name = j.optString("version_name");
            r.sha256 = j.optString("sha256");
            r.url = UpdateFlow.rawUrl(ref, "ALICE.apk", now);
            // Nothing else vouches for a download from the internet: no checksum, no install.
            return r.code > 0 && UpdateFlow.isSha256(r.sha256) ? r : null;
        } catch (Exception e) {
            return null;
        }
    }

    private static HttpURLConnection open(String url, String token, int readMs) throws IOException {
        HttpURLConnection h = (HttpURLConnection) new URL(url).openConnection();
        h.setConnectTimeout(10000);
        h.setReadTimeout(readMs);
        if (token != null) h.setRequestProperty("X-Alice-Token", token);
        return h;
    }

    private static String get(String url, String token, String accept, int readMs) throws IOException {
        HttpURLConnection h = open(url, token, readMs);
        if (accept != null) h.setRequestProperty("Accept", accept);
        try {
            if (h.getResponseCode() != 200) throw new UpdateFlow.HttpError(h.getResponseCode());
            try (InputStream in = h.getInputStream()) {
                java.io.ByteArrayOutputStream b = new java.io.ByteArrayOutputStream();
                byte[] buf = new byte[8192];
                int n;
                while ((n = in.read(buf)) > 0) b.write(buf, 0, n);
                return b.toString("UTF-8");
            }
        } finally {
            h.disconnect();
        }
    }

    /** If the user pressed "Update", tell them the result (from a background thread). */
    static void toast(Context c, String text) {
        new Handler(Looper.getMainLooper()).post(() -> Toast.makeText(c, text, Toast.LENGTH_LONG).show());
    }

    /** A failure in words the user can act on, not "HTTP 504" or a Java exception (#1102). */
    static String explain(Context c, Throwable e) {
        String raw = e == null ? "" : e.getMessage() != null ? e.getMessage() : e.getClass().getSimpleName();
        return text(c, e == null ? UpdateFlow.Reason.OTHER : UpdateFlow.reason(e), raw);
    }

    static String text(Context c, UpdateFlow.Reason r, String raw) {
        switch (r) {
            case UNREACHABLE: return c.getString(R.string.update_err_unreachable);
            case TIMEOUT: return c.getString(R.string.update_err_timeout);
            case OFFLINE: return c.getString(R.string.update_err_offline);
            case KEY: return c.getString(R.string.update_err_key);
            case NO_APP: return c.getString(R.string.update_err_no_app);
            case CORRUPT: return c.getString(R.string.update_err_corrupt);
            case STORAGE: return c.getString(R.string.update_err_storage);
            case PC_GITHUB: return c.getString(R.string.update_err_pc_github);
            case PC_NO_VERSION: return c.getString(R.string.update_err_pc_no_version);
            case SIGNER: return c.getString(R.string.update_conflict_body);
            case NETWORK: return c.getString(R.string.update_err_network);
            default: return c.getString(R.string.update_err_other, raw);
        }
    }

    /**
     * Download with resume: a broken connection continues where it stopped (Range) after a short wait, up to TRIES
     * times. One download used to fail the whole update at the first stall on mobile data or through the relay.
     */
    private static File download(Context c, Remote r) throws Exception {
        boolean checked = UpdateFlow.isSha256(r.sha256);
        // Named after the checksum, so a half-downloaded older version is never continued into this one.
        File out = new File(c.getCacheDir(), checked ? "update-" + r.sha256.substring(0, 16).toLowerCase() + ".apk" : "update.apk");
        File[] old = c.getCacheDir().listFiles((d, n) -> n.startsWith("update") && n.endsWith(".apk"));
        if (old != null) for (File f : old) if (!f.equals(out) || !checked) //noinspection ResultOfMethodCallIgnored
            f.delete();
        boolean restarted = false;
        IOException last = null;
        for (int i = 0; i < TRIES; i++) {
            if (i > 0) Thread.sleep(UpdateFlow.backoffMs(i - 1));
            try {
                fetch(r, out);
                if (!checked || r.sha256.equalsIgnoreCase(sha256(out))) return out;
                //noinspection ResultOfMethodCallIgnored
                out.delete();
                if (restarted) throw new UpdateFlow.BadHash();
                restarted = true;  // a resumed file can mix two versions if the source changed: once more from zero
                last = new UpdateFlow.BadHash();
            } catch (IOException e) {
                if (!UpdateFlow.retryable(e)) throw e;
                last = e;
            }
        }
        throw last != null ? last : new UpdateFlow.BadHash();
    }

    private static void fetch(Remote r, File out) throws IOException {
        long have = out.length();  // 0 when there is no file yet
        HttpURLConnection h = open(r.url, r.token, 60000);
        String range = UpdateFlow.range(have);
        if (range != null) h.setRequestProperty("Range", range);
        try {
            int code = h.getResponseCode();
            long keep = UpdateFlow.keep(code, have);
            if (keep == UpdateFlow.DONE) return;
            if (keep == UpdateFlow.FAIL) throw new UpdateFlow.HttpError(code);
            try (InputStream in = h.getInputStream(); OutputStream o = new FileOutputStream(out, keep > 0)) {
                byte[] buf = new byte[65536];
                int n;
                while ((n = in.read(buf)) > 0) o.write(buf, 0, n);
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

    private static void install(Context c, File apk) throws IOException {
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
            s.commit(PendingIntent.getBroadcast(c, id, done, flags).getIntentSender());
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
}
