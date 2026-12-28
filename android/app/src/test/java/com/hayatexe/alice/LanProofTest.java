package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNotEquals;
import static org.junit.Assert.assertTrue;

import com.hayatexe.alice.LanProof.Answer;

import org.junit.Test;

/** The home address gets nothing from the phone before the PC there has shown that it has the phone's key. */
public class LanProofTest {
    // The example tests/test_lan_proof.py checks the PC and the page with.
    private static final String KEY = "test-phone-key-000000000000", AT = "192.168.1.24:8765";
    private static final String NONCE = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
    private static final String PROOF = "f43db635a981919a8e65415834ce68fc6f909f38774946505d76d2c6a90d5509";
    private static final String PASS = "lan1.1790000000.b1c7a0cb726eb6ccaed87a1bb6ddd5622ada780cd86b3707a53b0c2718e42193";

    private static String body(long until, String proof) { return "{\"until\": " + until + ", \"proof\": \"" + proof + "\"}"; }

    private static Answer read(String body, String key, String at, String nonce) {
        return LanProof.read(200, "ALICE Python/3.12", body, key, at, nonce, false);
    }

    @Test
    public void thePairedPcProvesItself() {
        assertEquals(Answer.PROVED, read(body(1790000000L, PROOF), KEY, AT, NONCE));
        assertEquals(1790000000L, LanProof.until(body(1790000000L, PROOF)));
        assertEquals(PASS, LanProof.pass(KEY, AT, 1790000000L));
    }

    @Test
    public void anAnswerIsForOneKeyAddressNumberAndTime() {
        String said = body(1790000000L, PROOF);
        assertEquals(Answer.OTHER, read(said, "another-phone-key-0000000000", AT, NONCE));
        assertEquals(Answer.OTHER, read(said, KEY, "192.168.1.25:8765", NONCE));  // passed on from another address
        assertEquals(Answer.OTHER, read(said, KEY, AT, NONCE.replace('0', '1')));  // an answer heard earlier
        assertEquals(Answer.OTHER, read(body(1890000000L, PROOF), KEY, AT, NONCE));
        assertEquals(Answer.OTHER, read(body(1790000000L, PASS.substring(16)), KEY, AT, NONCE));
        for (String junk : new String[]{"", "{}", "<html>", "{\"proof\": \"x\"}", "null"}) assertEquals(junk, Answer.OTHER, read(junk, KEY, AT, NONCE));
    }

    @Test
    public void onlyAnAliceThatNeverProvedItselfCanBeAnOldOne() {
        assertEquals(Answer.OLD, LanProof.read(403, "ALICE Python/3.12", "", KEY, AT, NONCE, false));
        assertEquals(Answer.OTHER, LanProof.read(403, "ALICE Python/3.12", "", KEY, AT, NONCE, true));
        assertEquals(Answer.OTHER, LanProof.read(403, "nginx", "", KEY, AT, NONCE, false));
        assertEquals(Answer.OTHER, LanProof.read(404, null, "", KEY, AT, NONCE, false));
        assertEquals(Answer.OTHER, LanProof.read(302, "ALICE", "", KEY, AT, NONCE, false));
    }

    @Test
    public void theAddressIsTheOneThePcSees() {
        assertEquals(AT, LanProof.address("http://192.168.1.24:8765"));
        assertEquals("192.168.1.24:80", LanProof.address("http://192.168.1.24"));
        for (String no : new String[]{"https://relay.example.com", "", "nonsense", "http://"}) assertEquals(no, "", LanProof.address(no));
    }

    @Test
    public void everyQuestionIsNew() {
        String a = LanProof.nonce();
        assertTrue(a.matches("[0-9a-f]{64}"));
        assertNotEquals(a, LanProof.nonce());
    }
}
