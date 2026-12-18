package com.hayatexe.alice.account;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertTrue;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import org.json.JSONException;
import org.json.JSONObject;
import org.junit.Test;

/** AccountClient.open: the signed, streamed request the cloud chat uses (the phone's side of cloud_app.py). */
public class CloudRequestTest {
    private static final class Seen {
        final String method, url;
        final Map<String, String> headers;
        final byte[] body;

        Seen(String method, String url, Map<String, String> headers, byte[] body) {
            this.method = method;
            this.url = url;
            this.headers = headers;
            this.body = body;
        }
    }

    /** A client signed in and approved against a scripted server; refreshes answer with the next token. */
    private static AccountClient signedIn(AccountCrypto.DeviceKeys keys, int[] refreshes) throws Exception {
        AccountCrypto.PublicKeys server = AccountCrypto.DeviceKeys.generate().publicKeys;
        AccountClient.Transport http = (method, url, headers, body, timeout) -> {
            JSONObject out = new JSONObject();
            try {
                if (url.endsWith("/v1/server")) out.put("keys", server.toJson());
                else if (url.endsWith("/v1/signin")) {
                    out.put("account", "acc_test").put("device", new JSONObject().put("state", "approved"))
                            .put("tokens", new JSONObject().put("access", "access-1").put("refresh", "refresh-1"));
                } else if (url.endsWith("/v1/refresh")) {
                    refreshes[0]++;
                    out.put("tokens", new JSONObject().put("access", "access-2").put("refresh", "refresh-2"));
                }
            } catch (JSONException e) {
                throw new IOException(e);
            }
            return new AccountClient.Answer(200, out.toString().getBytes(StandardCharsets.UTF_8));
        };
        final JSONObject[] saved = {null};
        AccountClient c = new AccountClient("https://example.test", keys, "phone", "Test", new AccountClient.Store() {
            @Override public JSONObject load() { return saved[0]; }
            @Override public void save(JSONObject d) { saved[0] = d; }
        }, http);
        assertEquals("approved", c.signIn("ada", "pw", "123456"));
        return c;
    }

    private static AccountClient.Stream answer(int status, String body) {
        return new AccountClient.Stream(status, new HashMap<>(), new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8)), null);
    }

    @Test
    public void theRequestIsSignedLikeEveryAccountCall() throws Exception {
        AccountCrypto.DeviceKeys keys = AccountCrypto.DeviceKeys.generate();
        AccountClient c = signedIn(keys, new int[1]);
        List<Seen> seen = new ArrayList<>();
        c.useStreams((m, u, h, b, t) -> {
            seen.add(new Seen(m, u, h, b));
            return answer(200, "{\"ok\":true}");
        });
        byte[] body = "{\"sid\":\"0123456789abcdef0123456789abcdef\",\"text\":\"hi\"}".getBytes(StandardCharsets.UTF_8);
        String path = "/v1/app/api/v1/send";
        c.open("POST", path, body, 30_000).close();
        Seen s = seen.get(0);
        assertEquals("POST", s.method);
        assertEquals("https://example.test" + path, s.url);
        assertEquals("Bearer access-1", s.headers.get("Authorization"));
        assertEquals(keys.deviceId, s.headers.get("X-Alice-Device"));
        assertEquals("application/json", s.headers.get("Content-Type"));
        // the proof covers the method, the exact path, the time, the nonce and the body
        AccountCrypto.verify(keys.publicKeys, "request", AccountCrypto.requestMessage("POST", path, s.headers.get("X-Alice-Time"),
                s.headers.get("X-Alice-Nonce"), body), AccountCrypto.unb64(s.headers.get("X-Alice-Proof")));
        // a different path or body would not verify
        try {
            AccountCrypto.verify(keys.publicKeys, "request", AccountCrypto.requestMessage("POST", path + "?x=1",
                    s.headers.get("X-Alice-Time"), s.headers.get("X-Alice-Nonce"), body), AccountCrypto.unb64(s.headers.get("X-Alice-Proof")));
            throw new AssertionError("the proof must cover the path including its query");
        } catch (AccountError expected) {
            assertTrue(expected.getMessage().length() > 0);
        }
    }

    @Test
    public void aGetCarriesItsQueryInTheSignedPath() throws Exception {
        AccountCrypto.DeviceKeys keys = AccountCrypto.DeviceKeys.generate();
        AccountClient c = signedIn(keys, new int[1]);
        List<Seen> seen = new ArrayList<>();
        c.useStreams((m, u, h, b, t) -> {
            seen.add(new Seen(m, u, h, b));
            return answer(200, "[]");
        });
        String path = "/v1/app/api/v1/history?sid=0123456789abcdef0123456789abcdef&brief=1";
        c.open("GET", path, null, 30_000).close();
        Seen s = seen.get(0);
        assertEquals(0, s.body.length);
        assertTrue(!s.headers.containsKey("Content-Type"));
        AccountCrypto.verify(keys.publicKeys, "request", AccountCrypto.requestMessage("GET", path, s.headers.get("X-Alice-Time"),
                s.headers.get("X-Alice-Nonce"), new byte[0]), AccountCrypto.unb64(s.headers.get("X-Alice-Proof")));
    }

    @Test
    public void anExpiredTokenIsRefreshedOnceAndTheRequestSignedAgain() throws Exception {
        AccountCrypto.DeviceKeys keys = AccountCrypto.DeviceKeys.generate();
        int[] refreshes = {0};
        AccountClient c = signedIn(keys, refreshes);
        List<Seen> seen = new ArrayList<>();
        c.useStreams((m, u, h, b, t) -> {
            seen.add(new Seen(m, u, h, b));
            return h.get("Authorization").equals("Bearer access-1") ? answer(401, "{}") : answer(200, "{\"ok\":true}");
        });
        AccountClient.Stream s = c.open("GET", "/v1/app/api/v1/sessions", null, 30_000);
        assertEquals(200, s.status);
        assertEquals(1, refreshes[0]);
        assertEquals(2, seen.size());
        assertEquals("Bearer access-2", seen.get(1).headers.get("Authorization"));
        // a fresh nonce and proof, not the first request's
        assertTrue(!seen.get(0).headers.get("X-Alice-Nonce").equals(seen.get(1).headers.get("X-Alice-Nonce")));
    }

    @Test
    public void aSecondRefusalIsAnswered_notRetriedForever() throws Exception {
        AccountClient c = signedIn(AccountCrypto.DeviceKeys.generate(), new int[1]);
        int[] calls = {0};
        c.useStreams((m, u, h, b, t) -> {
            calls[0]++;
            return answer(401, "{}");
        });
        assertEquals(401, c.open("GET", "/v1/app/api/v1/hello", null, 30_000).status);
        assertEquals(2, calls[0]);
    }

    @Test
    public void anUnreachableServerIsAnAccountError() throws Exception {
        AccountClient c = signedIn(AccountCrypto.DeviceKeys.generate(), new int[1]);
        c.useStreams((m, u, h, b, t) -> {
            throw new IOException("no route");
        });
        try {
            c.open("GET", "/v1/app/api/v1/hello", null, 30_000);
            throw new AssertionError("expected an AccountError");
        } catch (AccountError e) {
            assertEquals(0, e.status);
        }
    }

    @Test
    public void notSignedInIsNotSentAtAll() throws Exception {
        AccountClient c = new AccountClient("https://example.test", AccountCrypto.DeviceKeys.generate(), "phone", "Test",
                new AccountClient.Store() {
                    @Override public JSONObject load() { return null; }
                    @Override public void save(JSONObject d) { }
                }, (m, u, h, b, t) -> new AccountClient.Answer(500, new byte[0]));
        c.useStreams((m, u, h, b, t) -> {
            throw new AssertionError("nothing may be sent");
        });
        try {
            c.open("GET", "/v1/app/api/v1/hello", null, 1000);
            throw new AssertionError("expected an AccountError");
        } catch (AccountError e) {
            assertEquals(401, e.status);
        }
    }
}
