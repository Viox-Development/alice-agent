package com.hayatexe.alice;

import org.json.JSONException;
import org.json.JSONObject;

import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

/**
 * How the phone knows its own PC on the home network, where an address says nothing about who is there
 * (alice/app/phone.py; the page does the same in backend.js). The phone makes up a number and asks for it without any key;
 * the PC answers with a signature made with the phone's key, for the address the phone dialled. After that the phone sends
 * a pass in the key's place: made from the key too, for this address and a few minutes. Pure, so it is unit tested.
 */
final class LanProof {
    static final String PATH = "/api/v1/lan/proof";

    /** Who answered at the PC's address. */
    enum Answer {
        /** nobody */
        NONE,
        /** the paired PC */
        PROVED,
        /** an ALICE from before the proof (0.10.0), or something that says it is one */
        OLD,
        /** something else, or an ALICE with another key */
        OTHER
    }

    private LanProof() {}

    /** "http://192.168.1.24:8765" as the PC signs it: "192.168.1.24:8765". "" when it isn't an http address. */
    static String address(String base) {
        try {
            URI u = new URI(base);
            if (!"http".equalsIgnoreCase(u.getScheme()) || u.getHost() == null) return "";
            return u.getHost() + ":" + (u.getPort() > 0 ? u.getPort() : 80);
        } catch (Exception e) {
            return "";
        }
    }

    static String nonce() {
        byte[] b = new byte[32];
        new SecureRandom().nextBytes(b);
        return hex(b);
    }

    /** What the answer to nonce says. provedBefore: this PC has shown it once, so it isn't an old ALICE. */
    static Answer read(int status, String server, String body, String key, String address, String nonce, boolean provedBefore) {
        if (status == 200) {
            try {
                JSONObject o = new JSONObject(body);
                String said = o.getString("proof"), right = mac(key, "proof", address, nonce, String.valueOf(o.getLong("until")));
                return MessageDigest.isEqual(right.getBytes(StandardCharsets.UTF_8), said.getBytes(StandardCharsets.UTF_8))
                        ? Answer.PROVED : Answer.OTHER;
            } catch (JSONException e) {
                return Answer.OTHER;
            }
        }
        boolean alice = server != null && server.startsWith("ALICE") && (status == 403 || status == 404);
        return alice && !provedBefore ? Answer.OLD : Answer.OTHER;
    }

    /** Until when the PC takes a pass, by its own clock (seconds), from an answer that proved itself. */
    static long until(String body) {
        try {
            return new JSONObject(body).getLong("until");
        } catch (JSONException e) {
            return 0;
        }
    }

    static String pass(String key, String address, long until) {
        return "lan1." + until + "." + mac(key, "pass", address, String.valueOf(until));
    }

    private static String mac(String key, String... parts) {
        try {
            Mac m = Mac.getInstance("HmacSHA256");
            m.init(new SecretKeySpec(key.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return hex(m.doFinal(("alice-lan/1\n" + String.join("\n", parts)).getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);  // every Android has HmacSHA256
        }
    }

    private static String hex(byte[] b) {
        StringBuilder s = new StringBuilder(b.length * 2);
        for (byte x : b) s.append(Character.forDigit((x >> 4) & 15, 16)).append(Character.forDigit(x & 15, 16));
        return s.toString();
    }
}
