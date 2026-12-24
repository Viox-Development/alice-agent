package com.hayatexe.alice.account;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.json.JSONObject;
import org.junit.Test;

/** The phone's side of the server's passkey calls (alice/account/passkeys.py, tests/test_account_passkeys.py). */
public class PasskeyCallsTest {
    private static final String IN = "{\"account\":\"acc_test\",\"device\":{\"state\":\"STATE\"},"
            + "\"tokens\":{\"access\":\"access-1\",\"refresh\":\"refresh-1\"}}";
    private static final String ANSWER = "{\"id\":\"AAAA\",\"rawId\":\"AAAA\",\"type\":\"public-key\",\"response\":{}}";

    private interface Ask { void run() throws AccountError; }

    private final AccountCrypto.DeviceKeys keys;
    private final Map<String, String> answers = new HashMap<>();  // the end of the path: what the server says
    private final Map<String, Integer> statuses = new HashMap<>();
    private final List<String> asked = new ArrayList<>();
    private JSONObject sent;
    private Map<String, String> headers;
    private JSONObject saved;

    public PasskeyCallsTest() throws AccountError {
        keys = AccountCrypto.DeviceKeys.generate();
        answers.put("/v1/server", "{\"keys\":" + AccountCrypto.DeviceKeys.generate().publicKeys.toJson() + "}");
    }

    private AccountClient at(String url) throws AccountError {
        return new AccountClient(url, keys, "phone", "Test", new AccountClient.Store() {
            @Override public JSONObject load() { return saved; }
            @Override public void save(JSONObject d) { saved = d; }
        }, (m, u, h, b, t) -> {
            String path = u.substring(u.indexOf("/v1/"));
            asked.add(path);
            headers = h;
            try {
                sent = b.length == 0 ? null : new JSONObject(new String(b, StandardCharsets.UTF_8));
            } catch (org.json.JSONException e) {
                throw new java.io.IOException(e);
            }
            int status = statuses.containsKey(path) ? statuses.get(path) : 200;
            String body = answers.containsKey(path) ? answers.get(path) : "{\"error\":\"no\"}";
            return new AccountClient.Answer(status, body.getBytes(StandardCharsets.UTF_8));
        });
    }

    private static String login(String rp) { return "{\"publicKey\":{\"challenge\":\"Y2g\",\"rpId\":\"" + rp + "\"}}"; }

    private static String register(String rp) {
        return "{\"publicKey\":{\"challenge\":\"Y2g\",\"rp\":{\"id\":\"" + rp + "\",\"name\":\"x\"}}}";
    }

    private static AccountError refused(Ask ask) {
        try {
            ask.run();
        } catch (AccountError e) {
            return e;
        }
        fail("expected an AccountError");
        return null;
    }

    private AccountClient signedIn(String state) throws Exception {
        AccountClient a = at("https://alicelabs.app/account");
        answers.put("/v1/passkeys/login/finish", IN.replace("STATE", state));
        assertEquals(state, a.passkeySignIn(ANSWER));
        return a;
    }

    @Test
    public void aSignInSendsTheAnswerWithThisPhonesKeys() throws Exception {
        AccountClient a = at("https://alicelabs.app/account");
        answers.put("/v1/passkeys/login/begin", login("alicelabs.app"));
        JSONObject question = new JSONObject(a.passkeyQuestion(false));
        assertEquals("Y2g", question.getString("challenge"));
        assertEquals(keys.deviceId, headers.get("X-Alice-Device"));
        assertFalse(headers.containsKey("Authorization"));  // nobody is signed in yet
        assertEquals("phone", sent.getString("kind"));
        assertTrue(asked.contains("/v1/server"));  // the server's keys are pinned first, as at every sign-in
        a = signedIn("pending");
        assertEquals("AAAA", sent.getJSONObject("credential").getString("id"));
        assertEquals("Test", sent.getString("device_name"));
        assertTrue(sent.has("device"));
        assertTrue(a.signedIn());
        assertEquals("pending", a.state());  // a passkey doesn't let a new phone in
    }

    @Test
    public void addingOneIsASignedInRequest() throws Exception {
        AccountClient a = signedIn("approved");
        answers.put("/v1/passkeys/register/begin", register("alicelabs.app"));
        answers.put("/v1/passkeys/register/finish", "{\"id\":\"AAAA\"}");
        assertEquals("x", new JSONObject(a.passkeyQuestion(true)).getJSONObject("rp").getString("name"));
        assertEquals("Bearer access-1", headers.get("Authorization"));
        a.passkeyAdd(ANSWER);
        assertEquals("AAAA", sent.getJSONObject("credential").getString("id"));
        assertEquals("Bearer access-1", headers.get("Authorization"));
    }

    @Test
    public void aQuestionForAnotherServersPasskeysIsNeverShown() throws Exception {
        AccountClient a = signedIn("approved");
        AccountClient own = at("https://alice.example.com:8443/x");
        for (String rp : new String[]{"alicelabs.app", "example.com", "sub.alice.example.com", "alice.example.com:8443", ""}) {
            answers.put("/v1/passkeys/login/begin", login(rp));
            assertEquals(rp, "passkey", refused(() -> own.passkeyQuestion(false)).code);
        }
        answers.put("/v1/passkeys/login/begin", login("alice.example.com"));
        own.passkeyQuestion(false);
        answers.put("/v1/passkeys/register/begin", register("alice.example.com"));
        assertEquals("passkey", refused(() -> a.passkeyQuestion(true)).code);
        answers.put("/v1/passkeys/register/begin", "{\"publicKey\":{\"challenge\":\"Y2g\",\"rpId\":\"alicelabs.app\"}}");
        assertEquals("passkey", refused(() -> a.passkeyQuestion(true)).code);
        answers.put("/v1/passkeys/login/begin", "{}");
        assertEquals("passkey", refused(() -> a.passkeyQuestion(false)).code);
    }

    @Test
    public void whatTheServerRefuses() throws Exception {
        AccountClient a = signedIn("approved");
        String begin = "/v1/passkeys/login/begin", finish = "/v1/passkeys/login/finish", add = "/v1/passkeys/register/begin";
        answers.put(begin, "{\"error\":\"Passkeys aren't available on this server\"}");
        statuses.put(begin, 404);
        assertEquals("passkey", refused(() -> a.passkeyQuestion(false)).code);
        statuses.put(begin, 429);
        assertEquals("", refused(() -> a.passkeyQuestion(false)).code);  // later, not in the browser
        answers.put(finish, "{\"error\":\"Passkey verification failed. Try again.\"}");
        statuses.put(finish, 401);
        assertEquals("passkey", refused(() -> a.passkeySignIn(ANSWER)).code);
        assertEquals("approved", a.state());  // what the phone had stays
        assertTrue(a.signedIn());
        answers.put(add, "{\"error\":\"Confirm that it's you first.\",\"code\":\"confirm\"}");
        statuses.put(add, 403);
        assertEquals("confirm", refused(() -> a.passkeyQuestion(true)).code);
        answers.put(add, "{\"error\":\"Remove an old passkey first.\"}");
        statuses.put(add, 400);
        assertEquals("Remove an old passkey first.", refused(() -> a.passkeyQuestion(true)).getMessage());
        assertEquals("", refused(() -> a.passkeyQuestion(true)).code);
        assertEquals("passkey", refused(() -> a.passkeySignIn("no json")).code);
    }
}
