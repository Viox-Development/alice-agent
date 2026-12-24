package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class WebViewAgeTest {
    @Test
    public void anOldWebViewIsToldFromOneThatWorks() {
        assertEquals(69, WebViewAge.major("69.0.3497.100"));
        assertTrue(WebViewAge.tooOld("69.0.3497.100"));
        assertTrue(WebViewAge.tooOld("87.0.4280.141"));
        assertFalse(WebViewAge.tooOld("88.0.4324.93"));
        assertFalse(WebViewAge.tooOld("133.0.6943.137"));
    }

    @Test
    public void aVersionThatCantBeReadIsNotHeldAgainstThePhone() {
        for (String v : new String[]{null, "", "unknown", "."}) assertFalse(WebViewAge.tooOld(v));
    }
}
