package com.hayatexe.alice;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;

public class TunnelWebTest {
    private static final String TAG = "<script src=\"/_alice/tunnel.js\"></script>";

    @Test
    public void theScriptGoesFirstInTheHead() {
        assertEquals("<!doctype html><html><head lang=\"en\">" + TAG + "<meta charset=\"utf-8\"></head>",
                TunnelWeb.withScript("<!doctype html><html><head lang=\"en\"><meta charset=\"utf-8\"></head>"));
        assertEquals("<HTML><HEAD>" + TAG + "<title>x</title>", TunnelWeb.withScript("<HTML><HEAD><title>x</title>"));
        assertEquals(TAG + "<p>no head</p>", TunnelWeb.withScript("<p>no head</p>"));
    }

    @Test
    public void aFileIsAlwaysAskedForWhole() {  // #1836: a 304 can't be given to the page
        Map<String, String> sent = new HashMap<>();
        sent.put("Accept", "*/*");
        sent.put("If-None-Match", "\"abc\"");
        sent.put("if-modified-since", "Thu, 24 Dec 2026 10:00:00 GMT");
        sent.put("Range", "bytes=0-1");
        sent.put("X-Alice-Token", "mine");
        Map<String, String> passed = TunnelWeb.passedOn(sent);
        assertEquals(new HashSet<>(Arrays.asList("Accept", "Range")), passed.keySet());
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
