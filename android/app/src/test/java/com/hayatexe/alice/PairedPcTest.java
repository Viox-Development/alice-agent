package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class PairedPcTest {
    private static final String PC = "http://192.168.1.20:8765/m?t=abc";

    @Test
    public void theRelayIsNotPartOfThePc() {
        assertEquals(PC, PairedPc.identity(PC + "&r=https%3A%2F%2Frelay.example"));
        assertFalse(PairedPc.replaced(PC, PC + "&r=https%3A%2F%2Frelay.example"));
        assertFalse(PairedPc.replaced(PC + "&r=x", PC));
    }

    @Test
    public void anotherPcOrKeyReplacesThePairing() {
        assertTrue(PairedPc.replaced(PC, "http://192.168.1.30:8765/m?t=abc"));
        assertTrue(PairedPc.replaced(PC, "http://192.168.1.20:8765/m?t=new"));
    }

    @Test
    public void aFirstPairingForgetsNothing() {
        assertFalse(PairedPc.replaced("", PC));
        assertFalse(PairedPc.replaced(null, PC));
    }
}
