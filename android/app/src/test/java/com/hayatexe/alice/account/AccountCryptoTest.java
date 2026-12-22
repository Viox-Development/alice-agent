package com.hayatexe.alice.account;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.BeforeClass;
import org.junit.Test;

/** The Java account code against vectors made by the Python side (tests/test_account_java.py makes them and checks
 * they still hold there), so the phone and a PC agree byte for byte. */
public class AccountCryptoTest {
    private static JSONObject v;
    private static AccountCrypto.DeviceKeys phone;
    private static AccountCrypto.DeviceKeys pc;
    private static DeviceLog.State state;

    @BeforeClass
    public static void load() throws Exception {
        try (InputStream in = AccountCryptoTest.class.getClassLoader().getResourceAsStream("account_vectors.json")) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
            v = new JSONObject(new String(out.toByteArray(), StandardCharsets.UTF_8));
        }
        phone = AccountCrypto.DeviceKeys.fromBytes(AccountCrypto.unb64(v.getJSONObject("keys").getString("phone")));
        pc = AccountCrypto.DeviceKeys.fromBytes(AccountCrypto.unb64(v.getJSONObject("keys").getString("pc")));
        state = DeviceLog.replay(v.getString("account"), v.getJSONArray("log"), -1, null);
    }

    private static byte[] b(String s) throws AccountError { return AccountCrypto.unb64(s); }

    @Test
    public void keysIdsAndFingerprintsMatchPython() throws Exception {
        assertEquals(v.getJSONObject("ids").getString("phone"), phone.deviceId);
        assertEquals(v.getJSONObject("ids").getString("pc"), pc.deviceId);
        JSONObject pub = v.getJSONObject("public").getJSONObject("phone");
        assertEquals(pub.getString("sign"), AccountCrypto.b64(phone.publicKeys.sign));
        assertEquals(pub.getString("box"), AccountCrypto.b64(phone.publicKeys.box));
        assertEquals(v.getJSONObject("fingerprints").getString("phone"), AccountCrypto.fingerprint(phone.publicKeys));
        assertEquals(v.getJSONObject("fingerprints").getString("pc"), AccountCrypto.fingerprint(pc.publicKeys));
    }

    @Test
    public void keysRoundTrip() throws Exception {
        AccountCrypto.DeviceKeys fresh = AccountCrypto.DeviceKeys.generate();
        AccountCrypto.DeviceKeys again = AccountCrypto.DeviceKeys.fromBytes(fresh.toBytes());
        assertEquals(fresh.deviceId, again.deviceId);
        AccountCrypto.verify(fresh.publicKeys, "request", new byte[]{1}, again.sign("request", new byte[]{1}));
    }

    @Test
    public void vaultKeysAndTheRecoveryCodeArePythons() throws Exception {
        JSONObject k = v.getJSONObject("vault");
        String account = v.getString("account"), name = k.getString("vault");
        int generation = k.getInt("generation");
        byte[] recovery = b(k.getString("recovery")), wrapped = b(k.getString("wrapped"));
        assertEquals(k.getString("recovery_code"), AccountCrypto.recoveryCode(recovery));
        assertArrayEquals(recovery, AccountCrypto.parseRecoveryCode(" " + k.getString("recovery_code").toLowerCase().replace("-", " ")
                .replace('o', '0').replace('i', '1').replace('b', '8')));
        String typo = k.getString("recovery_code");
        refused(() -> AccountCrypto.parseRecoveryCode((typo.charAt(0) == 'A' ? "B" : "A") + typo.substring(1)));
        refused(() -> AccountCrypto.parseRecoveryCode("AAAA"));
        assertEquals(k.getString("recovery_signer"), AccountCrypto.recoverySigner(recovery).deviceId);
        assertEquals(k.getString("verifier"), AccountCrypto.b64(Vault.recoveryVerifier(recovery)));
        Vault.Key opened = Vault.unwrap(phone, account, name, generation, wrapped);
        assertEquals(k.getString("key"), AccountCrypto.b64(opened.key));
        assertEquals(k.getString("pin"), opened.digest());
        assertArrayEquals(opened.key, Vault.recoveryUnwrap(recovery, account, name, generation, b(k.getString("recovery_wrapped"))).key);
        assertEquals(k.getString("wrap_message"), AccountCrypto.b64(Vault.wrapMessage(account, name, generation, phone.deviceId, wrapped)));
        refused(() -> Vault.unwrap(phone, account, name, generation + 1, wrapped));
        refused(() -> Vault.wrapFor(new Vault.Key("devices", 1, opened.key), account, pc.publicKeys, "server"));
        byte[] note = AccountCrypto.decrypt(b(k.getString("note_key")), b(k.getString("note")), "device-join", AccountCrypto.utf8(phone.deviceId));
        assertEquals("{\"code\":\"x\"}", new String(note, StandardCharsets.UTF_8));
        refused(() -> AccountCrypto.decrypt(b(k.getString("note_key")), b(k.getString("note")), "device-join", AccountCrypto.utf8(pc.deviceId)));
    }

    @Test
    public void aliceLinksAreReadWholeOrNotAtAll() throws Exception {
        String key = AccountCrypto.b64(new byte[32]);
        AliceLink join = AliceLink.parse("alice://join?s=https%3A%2F%2Falice.example&i=abcdefgh123&k=" + key + "&r=" + key);
        assertEquals("0".repeat(64), join.root);
        assertEquals("https://alice.example", join.server);
        assertEquals("abcdefgh123", join.invite);
        AliceLink again = AliceLink.parse(AliceLink.approve(phone.deviceId, "ABCD2345", AccountCrypto.fingerprint(phone.publicKeys)));
        assertEquals(phone.deviceId, again.device);
        assertEquals("ABCD2345", again.code);
        assertTrue(AccountCrypto.sameFingerprint(AccountCrypto.fingerprint(phone.publicKeys), again.fingerprint));
        assertEquals("abcdefgh123", AliceLink.parse("alice://linked?link=abcdefgh123&code=ABCD2345").link);
        for (String bad : new String[]{null, "", "https://alice.example/m?t=1", "alice://join", "alice://connect?url=x",
                "alice://join?s=http%3A%2F%2Falice.example&i=abcdefgh123&k=" + key + "&r=" + key,
                "alice://join?s=https%3A%2F%2Falice.example&i=abcdefgh123&k=" + key,  // it doesn't say which account
                "alice://join?s=https%3A%2F%2Fa.example&i=abcdefgh123&k=AAAA&r=" + key,
                "alice://approve?d=dev_1&c=ABCD2345&f=x", "alice://linked?link=../x&code=ABCD2345"}) {
            assertEquals(bad, null, AliceLink.parse(bad));
        }
    }

    @Test
    public void canonicalJsonIsPythons() throws Exception {
        JSONArray cases = v.getJSONArray("canonical");
        for (int i = 0; i < cases.length(); i++) {
            JSONObject c = cases.getJSONObject(i);
            assertEquals(c.getString("text"), AccountCrypto.canonical(c.get("value")));
        }
    }

    @Test
    public void signaturesAreTheSameBytes() throws Exception {
        JSONObject s = v.getJSONObject("signed");
        byte[] message = b(s.getString("message"));
        assertEquals(s.getString("signature"), AccountCrypto.b64(pc.sign(s.getString("context"), message)));
        AccountCrypto.verify(pc.publicKeys, "request", message, b(s.getString("signature")));
        refused(() -> AccountCrypto.verify(pc.publicKeys, "envelope", message, b(s.getString("signature"))));
        refused(() -> AccountCrypto.verify(phone.publicKeys, "request", message, b(s.getString("signature"))));
    }

    @Test
    public void requestMessageAndHeaders() throws Exception {
        JSONObject r = v.getJSONObject("request");
        assertArrayEquals(b(r.getString("message")), AccountCrypto.requestMessage(r.getString("method"),
                r.getString("path"), r.getString("stamp"), r.getString("nonce"), b(r.getString("body"))));
        Map<String, String> h = AccountCrypto.signRequest(phone, "POST", "/v1/x", new byte[]{'{', '}'}, 1_800_000_000L);
        assertEquals(phone.deviceId, h.get("X-Alice-Device"));
        AccountCrypto.verify(phone.publicKeys, "request", AccountCrypto.requestMessage("POST", "/v1/x",
                h.get("X-Alice-Time"), h.get("X-Alice-Nonce"), new byte[]{'{', '}'}), b(h.get("X-Alice-Proof")));
    }

    @Test
    public void opensWhatPythonSealedAndSealsBack() throws Exception {
        JSONObject s = v.getJSONObject("sealed");
        byte[] aad = b(s.getString("aad"));
        byte[] box = b(s.getString("box"));
        assertEquals(s.getString("plaintext"),
                new String(phone.open(box, s.getString("context"), aad), StandardCharsets.UTF_8));
        refused(() -> phone.open(box, "other", aad));
        refused(() -> phone.open(box, s.getString("context"), new byte[0]));
        refused(() -> pc.open(box, s.getString("context"), aad));
        byte[] mine = AccountCrypto.seal(pc.publicKeys, new byte[]{1, 2, 3}, "x", aad);
        assertArrayEquals(new byte[]{1, 2, 3}, pc.open(mine, "x", aad));
    }

    @Test
    public void deviceLogReplaysLikePython() throws Exception {
        JSONObject s = v.getJSONObject("log_state");
        assertEquals(s.getLong("seq"), state.seq);
        assertEquals(s.getString("head"), state.head);
        assertEquals(s.getString("fingerprint"), state.fingerprint());
        List<String> approved = new ArrayList<>(state.approved.keySet());
        Collections.sort(approved);
        JSONArray want = s.getJSONArray("approved");
        assertEquals(want.length(), approved.size());
        for (int i = 0; i < want.length(); i++) assertEquals(want.getString(i), approved.get(i));
        DeviceLog.State same = DeviceLog.replay(v.getString("account"), v.getJSONArray("log"), state.seq, state.head);
        assertEquals(state.head, same.head);
        refused(() -> DeviceLog.replay("acc_other", v.getJSONArray("log"), -1, null));
        JSONArray bad = v.getJSONArray("bad_logs");
        for (int i = 0; i < bad.length(); i++) {
            JSONObject c = bad.getJSONObject(i);
            JSONObject pin = c.optJSONObject("pinned");
            refused(() -> DeviceLog.replay(v.getString("account"), c.getJSONArray("log"),
                    pin == null ? -1 : pin.getLong("seq"), pin == null ? null : pin.getString("head")));
        }
    }

    @Test
    public void envelopesBothWays() throws Exception {
        long now = v.getLong("now");
        Envelope.Seen seen = new Envelope.Seen();
        Envelope.Opened o = Envelope.open(v.getJSONObject("envelope"), phone, v.getString("account"), state::lookup, seen, now);
        JSONObject expected = v.getJSONObject("opened");
        assertEquals(expected.getString("sender"), o.sender);
        assertEquals(expected.getString("kind"), o.kind);
        assertEquals(expected.getString("payload"), new String(o.payload, StandardCharsets.UTF_8));
        refused(() -> Envelope.open(v.getJSONObject("envelope"), phone, v.getString("account"), state::lookup, seen, now));
        JSONArray bad = v.getJSONArray("bad_envelopes");
        for (int i = 0; i < bad.length(); i++) {
            Object env = bad.get(i);
            refused(() -> Envelope.open(env, phone, v.getString("account"), state::lookup, new Envelope.Seen(), now));
        }
        JSONObject back = Envelope.seal(phone, pc.publicKeys, v.getString("account"), "message",
                "telefondan ğ".getBytes(StandardCharsets.UTF_8), now);
        Envelope.Opened got = Envelope.open(new JSONObject(back.toString()), pc, v.getString("account"), state::lookup,
                new Envelope.Seen(), now + 10);
        assertEquals(phone.deviceId, got.sender);
        assertEquals("telefondan ğ", new String(got.payload, StandardCharsets.UTF_8));
        refused(() -> Envelope.open(new JSONObject(back.toString()), pc, v.getString("account"), state::lookup,
                new Envelope.Seen(), now + 1000));
    }

    @Test
    public void serverAddresses() throws Exception {
        JSONArray urls = v.getJSONArray("urls");
        for (int i = 0; i < urls.length(); i++) {
            JSONArray c = urls.getJSONArray(i);
            String given = c.getString(0);
            if (c.isNull(1)) {
                try {
                    String got = AccountCrypto.checkUrl(given);
                    fail(given + " was accepted as " + got);
                } catch (AccountError expected) {
                    assertTrue(true);
                }
            } else {
                assertEquals(given, c.getString(1), AccountCrypto.checkUrl(given));
            }
        }
    }

    @Test
    public void seenDropsOldIds() {
        Envelope.Seen seen = new Envelope.Seen(10);
        assertTrue(seen.add("a", 100, 100));
        assertFalse(seen.add("a", 100, 105));
        assertTrue(seen.add("b", 200, 200));
        assertTrue(seen.add("a", 100, 200));
    }

    private interface Check { void run() throws Exception; }

    private static void refused(Check c) {
        try {
            c.run();
        } catch (AccountError expected) {
            return;
        } catch (Exception e) {
            fail("refused with " + e + " instead of AccountError");
        }
        fail("accepted");
    }
}
