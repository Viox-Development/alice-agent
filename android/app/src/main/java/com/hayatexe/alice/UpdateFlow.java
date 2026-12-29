package com.hayatexe.alice;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.IOException;
import java.net.ConnectException;
import java.net.NoRouteToHostException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * The self-update's decisions, kept free of Android classes so they run as plain JUnit tests (UpdateFlowTest): which
 * GitHub release counts, what in it is the app, whether it is newer, when to look again, how to continue a broken
 * download and which plain-words message a failure gets (#1102, #1214). The app updates from GitHub Releases only;
 * the PC no longer serves the APK.
 */
final class UpdateFlow {
    static final String REPO = "Viox-Development/alice-agent";
    /** GitHub's latest release: published only, never a draft or a pre-release. */
    static final String LATEST = "https://api.github.com/repos/" + REPO + "/releases/latest";
    static final String APK = "ALICE.apk";
    /** "<sha256>  ALICE.apk", written by the release workflow next to the APK. */
    static final String SUM = "ALICE.apk.sha256";
    /** {"version_code", "version_name", "sha256", "size"}: what the APK is, without downloading it. */
    static final String INFO = "ALICE.apk.json";
    /** The automatic check: once a day (on start and from the background service), never a loop. */
    static final long DAY_MS = 24L * 3600 * 1000;

    // at most 9 digits a part, so every part fits an int
    private static final Pattern TAG = Pattern.compile("^v(\\d{1,9})\\.(\\d{1,9})\\.(\\d{1,9})$");
    private static final Pattern VERSION = Pattern.compile("(\\d+)\\.(\\d+)(?:\\.(\\d+))?");
    private static final Pattern HEX64 = Pattern.compile("\\b([0-9a-fA-F]{64})\\b");

    /** Why an update failed, as the user should hear it. Updater turns each one into a strings.xml message. */
    enum Reason { UNREACHABLE, TIMEOUT, NO_RELEASE, NO_APP, NO_SUM, CORRUPT, STORAGE, SIGNER, NETWORK, RATE_LIMIT, OTHER }

    /** A failure with its reason already known (a release without the app, no checksum...). */
    static final class Failure extends IOException {
        final Reason reason;

        Failure(Reason reason, String detail) {
            super(detail);
            this.reason = reason;
        }
    }

    /** An answer other than the one asked for. */
    static final class HttpError extends IOException {
        final int code;

        HttpError(int code) {
            super("HTTP " + code);
            this.code = code;
        }
    }

    /** The downloaded file doesn't match its SHA-256. */
    static final class BadHash extends IOException {
        BadHash() {
            super("checksum mismatch");
        }
    }

    /** The app in a published release. */
    static final class Release {
        String tag = "", version = "", notesUrl = "", apkUrl = "", sumUrl = "", infoUrl = "";
        long size;
        /** GitHub's own checksum of the APK asset ("sha256:<hex>" in the API), or "" when it gives none. */
        String digest = "";
    }

    private UpdateFlow() {}

    /** The release from GitHub's releases/latest answer, or a Failure saying why it can't update the app. */
    static Release release(JSONObject j) throws Failure {
        if (j == null || j.optBoolean("draft") || j.optBoolean("prerelease")) {
            throw new Failure(Reason.NO_RELEASE, "not a published release");
        }
        String tag = j.optString("tag_name", "");
        Matcher m = TAG.matcher(tag);
        if (!m.matches()) throw new Failure(Reason.NO_RELEASE, "not a release tag: " + tag);
        Release r = new Release();
        r.tag = tag;
        r.version = tag.substring(1);
        r.notesUrl = j.optString("html_url", "");
        JSONArray assets = j.optJSONArray("assets");
        for (int i = 0; assets != null && i < assets.length(); i++) {
            JSONObject a = assets.optJSONObject(i);
            if (a == null || !"uploaded".equals(a.optString("state", "uploaded"))) continue;
            String name = a.optString("name"), url = a.optString("browser_download_url");
            if (!url.startsWith("https://")) continue;
            if (APK.equals(name)) {
                r.apkUrl = url;
                r.size = a.optLong("size", 0);
                String d = a.optString("digest", "");
                if (d.toLowerCase(Locale.ROOT).startsWith("sha256:") && isSha256(d.substring(7))) {
                    r.digest = d.substring(7).toLowerCase(Locale.ROOT);
                }
            } else if (SUM.equals(name)) {
                r.sumUrl = url;
            } else if (INFO.equals(name)) {
                r.infoUrl = url;
            }
        }
        if (r.apkUrl.isEmpty()) throw new Failure(Reason.NO_APP, tag + " has no " + APK);
        return r;
    }

    /** A download of one release asset. */
    interface Fetch {
        String get() throws IOException;
    }

    /**
     * An optional release asset (the checksum file, ALICE.apk.json): "" when the release lists it but GitHub answers
     * 404 for it. Such a release has no checksum (NO_SUM from expectedSha) rather than being no release at all: the 404
     * read as NO_RELEASE told the user that the release was missing (#1284).
     */
    static String optional(Fetch f) throws IOException {
        try {
            return f.get();
        } catch (HttpError e) {
            if (e.code == 404) return "";
            throw e;
        }
    }

    /** The checksum in a "<sha256>  ALICE.apk" file (sha256sum's format), or "" when there is none. */
    static String sumOf(String text) {
        if (text == null) return "";
        Matcher m = HEX64.matcher(text);
        return m.find() ? m.group(1).toLowerCase(Locale.ROOT) : "";
    }

    /**
     * The one checksum to verify against: every source that gives one must agree (the checksum file, ALICE.apk.json,
     * GitHub's digest). None at all is a Failure: nothing else vouches for a file from the internet.
     */
    static String expectedSha(String... sources) throws Failure {
        String want = "";
        for (String s : sources) {
            if (s == null || s.isEmpty()) continue;
            if (!isSha256(s)) throw new Failure(Reason.NO_SUM, "not a checksum: " + s);
            String v = s.toLowerCase(Locale.ROOT);
            if (want.isEmpty()) want = v;
            else if (!want.equals(v)) throw new Failure(Reason.CORRUPT, "the release's checksums disagree");
        }
        if (want.isEmpty()) throw new Failure(Reason.NO_SUM, "the release has no checksum for " + APK);
        return want;
    }

    /**
     * Is the release newer than the app? By versionCode when ALICE.apk.json gives one (each build has a higher one), else
     * by the version name against the release tag.
     */
    static boolean newer(long localCode, String localName, long remoteCode, String remoteName) {
        if (remoteCode > 0 && localCode > 0) return remoteCode > localCode;
        return compare(remoteName, localName) > 0;
    }

    /** "0.7.10" > "0.7.9"; "0.7.1-ci.5" counts as 0.7.1; unknown versions compare equal (never update on a guess). */
    static int compare(String a, String b) {
        int[] x = parse(a), y = parse(b);
        if (x == null || y == null) return 0;
        for (int i = 0; i < 3; i++) if (x[i] != y[i]) return x[i] < y[i] ? -1 : 1;
        return 0;
    }

    static int[] parse(String v) {
        Matcher m = VERSION.matcher(v == null ? "" : v);
        if (!m.find()) return null;
        try {
            return new int[]{Integer.parseInt(m.group(1)), Integer.parseInt(m.group(2)),
                    m.group(3) == null ? 0 : Integer.parseInt(m.group(3))};
        } catch (NumberFormatException e) {
            return null;  // a part too long for an int: an unknown version, not a crash
        }
    }

    /** What to do when an update is asked for, or the daily look comes round. */
    enum Next { START, SHOW_AGAIN, WAIT }

    /** Given to Android, no answer yet: it is copying or checking, or its answer was lost with the app. */
    static final long INSTALLING_MS = 10 * 60 * 1000L;

    /**
     * One update at a time. The install counts as running until Android has answered, not until it was handed over: a
     * second tap on Update used to download and hand over another one, and each asked its own questions.
     * working: looking or downloading now. handedOver: when the install was given to Android, 0 = none is out.
     * alive: Android still has it. asking: Android waits for the user, and its question can be shown again.
     */
    static Next next(boolean tapped, boolean working, long handedOver, boolean alive, boolean asking, long now) {
        if (working) return Next.WAIT;
        long age = now - handedOver;
        if (handedOver <= 0 || !alive || age < 0) return Next.START;
        if (asking) return age >= DAY_MS ? Next.START : tapped ? Next.SHOW_AGAIN : Next.WAIT;
        return age < INSTALLING_MS ? Next.WAIT : Next.START;
    }

    /** How an install ended, as the user should hear it. */
    enum Outcome { ASKING, DONE, CANCELLED, BLOCKED, CHECK_REFUSED, SIGNER, STORAGE, CORRUPT, OTHER }

    /**
     * PackageInstaller's answer (its STATUS_ numbers are part of Android's API). Android gives "aborted" both when the user
     * pressed Cancel and when the phone's app check (Play Protect) refused the file; only its message tells them apart.
     */
    static Outcome outcome(int status, String message) {
        String m = message == null ? "" : message.toUpperCase(Locale.ROOT);
        switch (status) {
            case -1: return Outcome.ASKING;
            case 0: return Outcome.DONE;
            case 2: return Outcome.BLOCKED;
            case 3: return m.contains("VERIFICATION") ? Outcome.CHECK_REFUSED : Outcome.CANCELLED;
            case 4: return Outcome.CORRUPT;
            case 5:
            case 7: return Outcome.SIGNER;
            case 6: return Outcome.STORAGE;
            default: return m.contains("VERIFICATION") ? Outcome.CHECK_REFUSED : Outcome.OTHER;
        }
    }

    /** The automatic check is due: a day after the last one (a clock set back counts as due). */
    static boolean due(long now, long last) {
        return last <= 0 || now < last || now - last >= DAY_MS;
    }

    /** The Range header that continues a download from `have` bytes, or null to start from the beginning. */
    static String range(long have) {
        return have > 0 ? "bytes=" + have + "-" : null;
    }

    static final long DONE = -1, FAIL = -2;

    /**
     * After asking for the rest of a file that has `have` bytes: the bytes to keep (0 = write it from the start),
     * DONE when the file was already whole (416 on a non-empty file), or FAIL for an error answer.
     */
    static long keep(int status, long have) {
        if (status == 206) return have;
        if (status == 200) return 0;
        if (status == 416 && have > 0) return DONE;
        return FAIL;
    }

    /** Worth another try within the same download: the connection or a server in between failed, not the request. */
    static boolean retryable(Throwable e) {
        if (e instanceof Failure) return false;
        if (e instanceof HttpError) {
            int c = ((HttpError) e).code;
            return c == 408 || c >= 500;
        }
        return e instanceof IOException && reason(e) != Reason.STORAGE && !(e instanceof BadHash);
    }

    /** Wait before try n (0-based) after a failure: 1, 2, 4, 8 seconds. A download is tried at most a few times. */
    static long backoffMs(int n) {
        return 1000L << Math.max(0, Math.min(n, 3));
    }

    static boolean isSha256(String s) {
        return s != null && s.matches("[0-9a-fA-F]{64}");
    }

    static Reason reason(Throwable e) {
        if (e instanceof Failure) return ((Failure) e).reason;
        if (e instanceof BadHash) return Reason.CORRUPT;
        if (e instanceof HttpError) {
            int c = ((HttpError) e).code;
            if (c == 403 || c == 429) return Reason.RATE_LIMIT;  // GitHub's limit for requests without an account
            if (c == 404) return Reason.NO_RELEASE;
            if (c == 504 || c == 408) return Reason.TIMEOUT;
            if (c >= 500) return Reason.UNREACHABLE;
            return Reason.OTHER;
        }
        if (e instanceof SocketTimeoutException) return Reason.TIMEOUT;
        if (e instanceof UnknownHostException || e instanceof ConnectException || e instanceof NoRouteToHostException) {
            return Reason.UNREACHABLE;
        }
        String m = String.valueOf(e.getMessage());
        if (m.contains("ENOSPC") || m.contains("No space left")) return Reason.STORAGE;
        if (e instanceof IOException) return Reason.NETWORK;
        return Reason.OTHER;
    }
}
