package com.hayatexe.alice;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.nio.charset.StandardCharsets;
import java.util.Base64;

public class TunnelWebTest {
    private static final String TAG = "<script src=\"/_alice/tunnel.js\"></script>";

    @Test
    public void theScriptGoesFirstInTheHead() {
        assertEquals("<!doctype html><html><head lang=\"en\">" + TAG + "<meta charset=\"utf-8\"></head>",
                TunnelWeb.withScript("<!doctype html><html><head lang=\"en\"><meta charset=\"utf-8\"></head>"));
        assertEquals("<HTML><HEAD>" + TAG + "<title>x</title>", TunnelWeb.withScript("<HTML><HEAD><title>x</title>"));
        assertEquals(TAG + "<p>no head</p>", TunnelWeb.withScript("<p>no head</p>"));
    }

    private static String b64(String s) {
        return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }

    @Test
    public void aBodyIsTakenOnce() {
        TunnelWeb.Bodies b = new TunnelWeb.Bodies();
        assertTrue(b.stash("b1", b64("{\"a\":1}")));
        assertArrayEquals("{\"a\":1}".getBytes(StandardCharsets.UTF_8), b.take("b1"));
        assertNull(b.take("b1"));
        assertNull(b.take("never"));
    }

    @Test
    public void badBodiesAreRefused() {
        TunnelWeb.Bodies b = new TunnelWeb.Bodies();
        assertFalse(b.stash(null, b64("x")));
        assertFalse(b.stash("b1", null));
        assertFalse(b.stash("b1", "not base64 !!"));
        assertFalse(b.stash(new String(new char[65]).replace('\0', 'x'), b64("x")));
    }

    @Test
    public void oldBodiesMakeRoomForNewOnes() {
        TunnelWeb.Bodies b = new TunnelWeb.Bodies();
        String big = Base64.getEncoder().encodeToString(new byte[40 * 1024 * 1024]);
        assertTrue(b.stash("first", big));
        assertTrue(b.stash("second", big));
        assertNull(b.take("first"));
        assertEquals(40 * 1024 * 1024, b.take("second").length);
    }
}
