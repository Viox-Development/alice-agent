package com.hayatexe.alice;

import java.io.IOException;
import java.net.ConnectException;
import java.net.NoRouteToHostException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;

/**
 * The self-update's decisions, kept free of Android classes so they run as plain JUnit tests (src/test): where to
 * download from, how to continue a broken download, and which plain-words message a failure gets (#1102).
 */
final class UpdateFlow {
    static final String REPO = "Viox-Development/alice-agent";
    static final String BRANCH = "android-apk";

    /** Why an update failed, as the user should hear it. Updater turns each one into a strings.xml message. */
    enum Reason { UNREACHABLE, TIMEOUT, OFFLINE, KEY, NO_APP, CORRUPT, STORAGE, PC_GITHUB, PC_NO_VERSION, SIGNER, NETWORK, OTHER }

    /** Where the new APK comes from. */
    enum Source { PC, GITHUB, NONE }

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

    private UpdateFlow() {}

    /**
     * The computer on the home network first: it is fast and works without the phone's own internet. GitHub when the
     * computer has nothing newer (it is off, its own download failed, or it lags behind GitHub).
     */
    static Source pick(long local, long pc, long github) {
        if (pc > local && pc >= github) return Source.PC;
        if (github > local) return Source.GITHUB;
        return Source.NONE;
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

    /** Worth another try: the connection or a server in between failed, not the request itself. */
    static boolean retryable(Throwable e) {
        if (e instanceof HttpError) {
            int c = ((HttpError) e).code;
            return c == 408 || c == 429 || c >= 500;
        }
        return e instanceof IOException && reason(e) != Reason.STORAGE && !(e instanceof BadHash);
    }

    /** Wait before try n (0-based) after a failure: 1, 2, 4, 8 seconds. */
    static long backoffMs(int n) {
        return 1000L << Math.max(0, Math.min(n, 3));
    }

    static boolean isSha256(String s) {
        return s != null && s.matches("[0-9a-fA-F]{64}");
    }

    static boolean isCommit(String s) {
        return s != null && s.matches("[0-9a-f]{40}");
    }

    /** GitHub's API answers with just the commit id of the branch (no JSON) for this Accept header. */
    static String commitUrl() {
        return "https://api.github.com/repos/" + REPO + "/commits/" + BRANCH;
    }

    /**
     * A file on the android-apk branch. Read at the branch's exact commit when known: raw.githubusercontent.com caches
     * a branch name for minutes, so a stale version.json could come with a fresh APK. Without the commit, a changing
     * query string asks past that cache.
     */
    static String rawUrl(String ref, String name, long now) {
        String base = "https://raw.githubusercontent.com/" + REPO + "/" + ref + "/" + name;
        return isCommit(ref) ? base : base + "?t=" + now;
    }

    static Reason reason(Throwable e) {
        if (e instanceof BadHash) return Reason.CORRUPT;
        if (e instanceof HttpError) {
            int c = ((HttpError) e).code;
            if (c == 401 || c == 403) return Reason.KEY;
            if (c == 404) return Reason.NO_APP;
            if (c == 502 || c == 503) return Reason.OFFLINE;
            if (c == 504 || c == 408) return Reason.TIMEOUT;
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

    /** The computer's "error_code" (alice/app/phone_apk.py), or null when it has none the phone knows. */
    static Reason pcReason(String code) {
        if (code == null) return null;
        switch (code) {
            case "no_source":
            case "fetch_failed":
                return Reason.PC_GITHUB;
            case "no_version":
                return Reason.PC_NO_VERSION;
            case "damaged":
                return Reason.CORRUPT;
            case "signer_changed":
                return Reason.SIGNER;
            default:
                return null;
        }
    }
}
