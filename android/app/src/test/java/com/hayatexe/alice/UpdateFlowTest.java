package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.IOException;
import java.net.ConnectException;
import java.net.SocketTimeoutException;
import java.net.UnknownHostException;

import org.junit.Test;

/** The self-update's decisions (#1102). Plain JVM: `./gradlew testReleaseUnitTest`. */
public class UpdateFlowTest {
    @Test
    public void computerFirstWhenItHasTheNewVersion() {
        assertEquals(UpdateFlow.Source.PC, UpdateFlow.pick(60, 67, 0));
        assertEquals(UpdateFlow.Source.PC, UpdateFlow.pick(60, 67, 67));
    }

    @Test
    public void githubWhenTheComputerHasNothingNewer() {
        assertEquals(UpdateFlow.Source.GITHUB, UpdateFlow.pick(60, 0, 67));   // computer off or failed
        assertEquals(UpdateFlow.Source.GITHUB, UpdateFlow.pick(60, 60, 67));  // computer's own download failed
        assertEquals(UpdateFlow.Source.GITHUB, UpdateFlow.pick(60, 65, 67));  // computer lags behind
    }

    @Test
    public void nothingWhenUpToDate() {
        assertEquals(UpdateFlow.Source.NONE, UpdateFlow.pick(67, 67, 67));
        assertEquals(UpdateFlow.Source.NONE, UpdateFlow.pick(67, 0, 0));
        assertEquals(UpdateFlow.Source.NONE, UpdateFlow.pick(68, 67, 0));  // never back to an older build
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
        assertFalse(UpdateFlow.retryable(new UpdateFlow.HttpError(403)));
        assertFalse(UpdateFlow.retryable(new IOException("write failed: ENOSPC (No space left on device)")));
        assertFalse(UpdateFlow.retryable(new UpdateFlow.BadHash()));
        assertEquals(1000, UpdateFlow.backoffMs(0));
        assertEquals(8000, UpdateFlow.backoffMs(9));
    }

    @Test
    public void failuresGetWordsTheUserCanActOn() {
        assertEquals(UpdateFlow.Reason.TIMEOUT, UpdateFlow.reason(new UpdateFlow.HttpError(504)));  // relay gave up
        assertEquals(UpdateFlow.Reason.OFFLINE, UpdateFlow.reason(new UpdateFlow.HttpError(503)));
        assertEquals(UpdateFlow.Reason.KEY, UpdateFlow.reason(new UpdateFlow.HttpError(403)));
        assertEquals(UpdateFlow.Reason.NO_APP, UpdateFlow.reason(new UpdateFlow.HttpError(404)));
        assertEquals(UpdateFlow.Reason.TIMEOUT, UpdateFlow.reason(new SocketTimeoutException("timeout")));
        assertEquals(UpdateFlow.Reason.UNREACHABLE, UpdateFlow.reason(new ConnectException("failed to connect")));
        assertEquals(UpdateFlow.Reason.UNREACHABLE, UpdateFlow.reason(new UnknownHostException("raw.githubusercontent.com")));
        assertEquals(UpdateFlow.Reason.STORAGE, UpdateFlow.reason(new IOException("ENOSPC")));
        assertEquals(UpdateFlow.Reason.CORRUPT, UpdateFlow.reason(new UpdateFlow.BadHash()));
        assertEquals(UpdateFlow.Reason.NETWORK, UpdateFlow.reason(new IOException("unexpected end of stream")));
        assertEquals(UpdateFlow.Reason.OTHER, UpdateFlow.reason(new IllegalStateException("x")));
    }

    @Test
    public void computerErrorCodesMapToReasons() {
        assertEquals(UpdateFlow.Reason.PC_GITHUB, UpdateFlow.pcReason("fetch_failed"));
        assertEquals(UpdateFlow.Reason.PC_GITHUB, UpdateFlow.pcReason("no_source"));
        assertEquals(UpdateFlow.Reason.PC_NO_VERSION, UpdateFlow.pcReason("no_version"));
        assertEquals(UpdateFlow.Reason.CORRUPT, UpdateFlow.pcReason("damaged"));
        assertEquals(UpdateFlow.Reason.SIGNER, UpdateFlow.pcReason("signer_changed"));
        assertNull(UpdateFlow.pcReason("something_new"));
        assertNull(UpdateFlow.pcReason(null));
    }

    @Test
    public void githubUrlsPinTheCommitWhenKnown() {
        String commit = "85613f17d19319dec5dcc9a6952b3c5e502591b2";
        assertEquals("https://raw.githubusercontent.com/Viox-Development/alice-agent/" + commit + "/ALICE.apk",
                UpdateFlow.rawUrl(commit, "ALICE.apk", 5));
        assertEquals("https://raw.githubusercontent.com/Viox-Development/alice-agent/android-apk/version.json?t=5",
                UpdateFlow.rawUrl("android-apk", "version.json", 5));
        assertTrue(UpdateFlow.isSha256("95a26401d19c8d28188134ab863d7999768aa5f5c23a62aa146419d3475bc608"));
        assertFalse(UpdateFlow.isSha256(""));
        assertFalse(UpdateFlow.isCommit("android-apk"));
    }
}
