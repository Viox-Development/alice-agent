package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.IOException;
import java.net.ConnectException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

/** The self-update's decisions (#1102, #1214). Plain JVM: `./gradlew testDebugUnitTest`. */
public class UpdateFlowTest {
    private static final String SHA = "95a26401d19c8d28188134ab863d7999768aa5f5c23a62aa146419d3475bc608";
    private static final String DL = "https://github.com/Viox-Development/alice-agent/releases/download/v0.7.2/";

    private static JSONObject asset(String name, long size, String digest) throws Exception {
        JSONObject a = new JSONObject().put("name", name).put("size", size).put("state", "uploaded")
                .put("browser_download_url", DL + name);
        if (digest != null) a.put("digest", digest);
        return a;
    }

    private static JSONObject release(boolean draft, boolean pre, String tag, JSONObject... assets) throws Exception {
        JSONArray a = new JSONArray();
        for (JSONObject x : assets) a.put(x);
        return new JSONObject().put("draft", draft).put("prerelease", pre).put("tag_name", tag)
                .put("html_url", "https://github.com/Viox-Development/alice-agent/releases/tag/" + tag).put("assets", a);
    }

    private static UpdateFlow.Reason failure(JSONObject j) {
        try {
            UpdateFlow.release(j);
        } catch (UpdateFlow.Failure f) {
            return f.reason;
        }
        fail("expected a failure");
        return null;
    }

    @Test
    public void aPublishedReleaseWithTheApp() throws Exception {
        UpdateFlow.Release r = UpdateFlow.release(release(false, false, "v0.7.2",
                asset("ALICE-Setup.exe", 9, null), asset("ALICE.apk", 3600845, "sha256:" + SHA.toUpperCase()),
                asset("ALICE.apk.sha256", 76, null), asset("ALICE.apk.json", 120, null)));
        assertEquals("0.7.2", r.version);
        assertEquals(DL + "ALICE.apk", r.apkUrl);
        assertEquals(DL + "ALICE.apk.sha256", r.sumUrl);
        assertEquals(DL + "ALICE.apk.json", r.infoUrl);
        assertEquals(3600845, r.size);
        assertEquals(SHA, r.digest);
        assertTrue(r.notesUrl.endsWith("/tag/v0.7.2"));
    }

    @Test
    public void draftsAndPrereleasesAreNeverOffered() throws Exception {
        assertEquals(UpdateFlow.Reason.NO_RELEASE, failure(release(true, false, "v0.7.3", asset("ALICE.apk", 1, null))));
        assertEquals(UpdateFlow.Reason.NO_RELEASE, failure(release(false, true, "v0.7.3", asset("ALICE.apk", 1, null))));
        assertEquals(UpdateFlow.Reason.NO_RELEASE, failure(release(false, false, "v0.7.3-beta.1", asset("ALICE.apk", 1, null))));
        assertEquals(UpdateFlow.Reason.NO_RELEASE, failure(release(false, false, "windows", asset("ALICE.apk", 1, null))));
        assertEquals(UpdateFlow.Reason.NO_RELEASE, failure(release(false, false, "v0.7.99999999999", asset("ALICE.apk", 1, null))));
        assertEquals(UpdateFlow.Reason.NO_RELEASE, failure(null));
    }

    @Test
    public void aReleaseWithoutTheAppSaysSo() throws Exception {
        assertEquals(UpdateFlow.Reason.NO_APP, failure(release(false, false, "v0.7.2", asset("ALICE-Setup.exe", 9, null))));
        // an upload still running doesn't count
        JSONObject half = asset("ALICE.apk", 1, null).put("state", "starter");
        assertEquals(UpdateFlow.Reason.NO_APP, failure(release(false, false, "v0.7.2", half)));
    }

    @Test
    public void checksums() throws Exception {
        assertEquals(SHA, UpdateFlow.sumOf(SHA + "  ALICE.apk\n"));
        assertEquals("", UpdateFlow.sumOf("nothing here"));
        assertEquals(SHA, UpdateFlow.expectedSha(SHA, "", SHA.toUpperCase()));
        assertEquals(SHA, UpdateFlow.expectedSha("", null, SHA));
        try {
            UpdateFlow.expectedSha("", "", "");
            fail("no checksum must refuse the install");
        } catch (UpdateFlow.Failure f) {
            assertEquals(UpdateFlow.Reason.NO_SUM, f.reason);
        }
        try {
            UpdateFlow.expectedSha(SHA, SHA.replace('9', '8'));
            fail("disagreeing checksums must refuse the install");
        } catch (UpdateFlow.Failure f) {
            assertEquals(UpdateFlow.Reason.CORRUPT, f.reason);
        }
    }

    @Test
    public void newerByVersionCodeElseByName() {
        assertTrue(UpdateFlow.newer(213, "0.7.1", 220, "0.7.2"));
        assertFalse(UpdateFlow.newer(220, "0.7.2", 220, "0.7.2"));
        assertFalse(UpdateFlow.newer(221, "0.7.2-ci.221", 220, "0.7.2"));  // never back to an older build
        // no ALICE.apk.json: the tag against the app's version name
        assertTrue(UpdateFlow.newer(213, "0.7.1", 0, "0.7.2"));
        assertTrue(UpdateFlow.newer(213, "0.7.9", 0, "0.7.10"));
        assertFalse(UpdateFlow.newer(213, "0.7.2-ci.9", 0, "0.7.2"));
        assertFalse(UpdateFlow.newer(213, "?", 0, "0.7.2"));  // unknown: never update on a guess
        assertEquals(-1, UpdateFlow.compare("0.7.0", "0.7.1"));
        assertNull(UpdateFlow.parse("x"));
        assertNull(UpdateFlow.parse("0.7.99999999999"));  // too long for an int: unknown, not a crash
        assertEquals(0, UpdateFlow.compare("0.7.99999999999", "0.7.1"));
    }

    @Test
    public void theAutomaticCheckRunsOnceADay() {
        long day = UpdateFlow.DAY_MS;
        assertTrue(UpdateFlow.due(1000, 0));
        assertFalse(UpdateFlow.due(10 * day, 10 * day - 1000));
        assertFalse(UpdateFlow.due(10 * day, 9 * day + 1));
        assertTrue(UpdateFlow.due(10 * day, 9 * day));
        assertTrue(UpdateFlow.due(5 * day, 9 * day));  // the clock went back
    }

    @Test
    public void resumesAPartialDownload() {
        assertNull(UpdateFlow.range(0));
        assertEquals("bytes=1000-", UpdateFlow.range(1000));
        assertEquals(1000, UpdateFlow.keep(206, 1000));
        assertEquals(0, UpdateFlow.keep(200, 1000));   // the server ignored Range: start over
        assertEquals(UpdateFlow.DONE, UpdateFlow.keep(416, 2457393));
        assertEquals(UpdateFlow.FAIL, UpdateFlow.keep(416, 0));
        assertEquals(UpdateFlow.FAIL, UpdateFlow.keep(404, 0));
        assertEquals(UpdateFlow.FAIL, UpdateFlow.keep(504, 1000));
    }

    @Test
    public void retriesOnlyWhatAnotherTryCanFix() {
        assertTrue(UpdateFlow.retryable(new SocketTimeoutException()));
        assertTrue(UpdateFlow.retryable(new IOException("unexpected end of stream")));
        assertTrue(UpdateFlow.retryable(new UpdateFlow.HttpError(504)));
        assertTrue(UpdateFlow.retryable(new UpdateFlow.HttpError(502)));
        assertFalse(UpdateFlow.retryable(new UpdateFlow.HttpError(404)));
        assertFalse(UpdateFlow.retryable(new UpdateFlow.HttpError(403)));  // rate limited: tomorrow, not now
        assertFalse(UpdateFlow.retryable(new UpdateFlow.HttpError(429)));
        assertFalse(UpdateFlow.retryable(new IOException("write failed: ENOSPC (No space left on device)")));
        assertFalse(UpdateFlow.retryable(new UpdateFlow.BadHash()));
        assertFalse(UpdateFlow.retryable(new UpdateFlow.Failure(UpdateFlow.Reason.NO_APP, "x")));
        assertEquals(1000, UpdateFlow.backoffMs(0));
        assertEquals(8000, UpdateFlow.backoffMs(9));
    }

    @Test
    public void failuresGetWordsTheUserCanActOn() {
        assertEquals(UpdateFlow.Reason.TIMEOUT, UpdateFlow.reason(new UpdateFlow.HttpError(504)));
        assertEquals(UpdateFlow.Reason.RATE_LIMIT, UpdateFlow.reason(new UpdateFlow.HttpError(403)));
        assertEquals(UpdateFlow.Reason.NO_RELEASE, UpdateFlow.reason(new UpdateFlow.HttpError(404)));
        assertEquals(UpdateFlow.Reason.TIMEOUT, UpdateFlow.reason(new SocketTimeoutException("timeout")));
        assertEquals(UpdateFlow.Reason.UNREACHABLE, UpdateFlow.reason(new ConnectException("failed to connect")));
        assertEquals(UpdateFlow.Reason.UNREACHABLE, UpdateFlow.reason(new UnknownHostException("api.github.com")));
        assertEquals(UpdateFlow.Reason.STORAGE, UpdateFlow.reason(new IOException("ENOSPC")));
        assertEquals(UpdateFlow.Reason.CORRUPT, UpdateFlow.reason(new UpdateFlow.BadHash()));
        assertEquals(UpdateFlow.Reason.NETWORK, UpdateFlow.reason(new IOException("unexpected end of stream")));
        assertEquals(UpdateFlow.Reason.NO_SUM, UpdateFlow.reason(new UpdateFlow.Failure(UpdateFlow.Reason.NO_SUM, "x")));
        assertEquals(UpdateFlow.Reason.OTHER, UpdateFlow.reason(new IllegalStateException("x")));
    }

    @Test
    public void onlyOneUpdateAtATime() {
        long now = 1_000_000_000_000L, min = 60_000L;
        // nothing is out
        assertEquals(UpdateFlow.Next.START, UpdateFlow.next(true, false, 0, false, false, now));
        // looking or downloading: a second tap starts nothing
        assertEquals(UpdateFlow.Next.WAIT, UpdateFlow.next(true, true, 0, false, false, now));
        // handed over, Android hasn't answered yet
        assertEquals(UpdateFlow.Next.WAIT, UpdateFlow.next(true, false, now - min, true, false, now));
        // its answer never came
        assertEquals(UpdateFlow.Next.START, UpdateFlow.next(true, false, now - 11 * min, true, false, now));
        // Android asks the user: a tap brings its question back, the daily look leaves it alone
        assertEquals(UpdateFlow.Next.SHOW_AGAIN, UpdateFlow.next(true, false, now - 30 * min, true, true, now));
        assertEquals(UpdateFlow.Next.WAIT, UpdateFlow.next(false, false, now - 30 * min, true, true, now));
        // a question of yesterday, an install that Android dropped, a clock set back
        assertEquals(UpdateFlow.Next.START, UpdateFlow.next(false, false, now - UpdateFlow.DAY_MS, true, true, now));
        assertEquals(UpdateFlow.Next.START, UpdateFlow.next(true, false, now - min, false, true, now));
        assertEquals(UpdateFlow.Next.START, UpdateFlow.next(true, false, now + min, true, true, now));
    }

    @Test
    public void cancelledAndBlockedAreNotTheSame() {
        assertEquals(UpdateFlow.Outcome.ASKING, UpdateFlow.outcome(-1, null));
        assertEquals(UpdateFlow.Outcome.DONE, UpdateFlow.outcome(0, null));
        assertEquals(UpdateFlow.Outcome.CANCELLED, UpdateFlow.outcome(3, "INSTALL_FAILED_ABORTED: User rejected permissions"));
        assertEquals(UpdateFlow.Outcome.CANCELLED, UpdateFlow.outcome(3, null));
        assertEquals(UpdateFlow.Outcome.CHECK_REFUSED, UpdateFlow.outcome(3, "INSTALL_FAILED_VERIFICATION_FAILURE: Install not allowed"));
        assertEquals(UpdateFlow.Outcome.BLOCKED, UpdateFlow.outcome(2, ""));
        assertEquals(UpdateFlow.Outcome.CORRUPT, UpdateFlow.outcome(4, ""));
        assertEquals(UpdateFlow.Outcome.SIGNER, UpdateFlow.outcome(5, ""));
        assertEquals(UpdateFlow.Outcome.STORAGE, UpdateFlow.outcome(6, ""));
        assertEquals(UpdateFlow.Outcome.OTHER, UpdateFlow.outcome(1, "?"));
    }

    @Test
    public void aListedChecksumThatIsGoneIsNoChecksumNotNoRelease() throws Exception {
        // #1284: the release lists ALICE.apk.sha256 but GitHub answers 404 for it
        assertEquals("", UpdateFlow.optional(() -> {
            throw new UpdateFlow.HttpError(404);
        }));
        assertEquals("text", UpdateFlow.optional(() -> "text"));
        try {
            UpdateFlow.optional(() -> {
                throw new UpdateFlow.HttpError(503);
            });
            fail("only a 404 means the asset is gone");
        } catch (UpdateFlow.HttpError e) {
            assertEquals(503, e.code);
        }
        try {
            UpdateFlow.expectedSha(UpdateFlow.sumOf(""), "", "");
            fail("no checksum at all must not install");
        } catch (UpdateFlow.Failure f) {
            assertEquals(UpdateFlow.Reason.NO_SUM, f.reason);
        }
    }
}
