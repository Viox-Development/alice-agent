package com.hayatexe.alice.account;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;
import static org.junit.Assert.fail;

import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.Collections;

import org.json.JSONObject;
import org.junit.Test;

/** Where the account server is: under a path of its name, at an address from before, or somebody's own (the phone's side of
 *  tests/test_account_client.py). */
public class ServerAddressTest {
    private static final String NOW = AccountClient.DEFAULT_SERVER;

    private final AccountCrypto.DeviceKeys keys;
    private final AccountCrypto.PublicKeys server;
    private JSONObject saved;
    private String asked = "";
    private JSONObject begun = new JSONObject();

    private final AccountClient.Store store = new AccountClient.Store() {
        @Override public JSONObject load() { return saved; }
        @Override public void save(JSONObject d) { saved = d; }
    };

    public ServerAddressTest() throws AccountError {
        keys = AccountCrypto.DeviceKeys.generate();
        server = AccountCrypto.DeviceKeys.generate().publicKeys;
    }

    private static AccountClient.Answer answer(int status, String body) {
        return new AccountClient.Answer(status, body.getBytes(StandardCharsets.UTF_8));
    }

    private AccountClient at(String url) throws AccountError {
        return new AccountClient(url, keys, "phone", "Test", store, (m, u, h, b, t) -> {
            asked = u;
            return answer(200, u.endsWith("/v1/server") ? "{\"keys\":" + server.toJson() + "}" : begun.toString());
        });
    }

    /** What an app from before the move left: signed in, the tokens sealed for the address of then. */
    private void signedInAt(String url) throws Exception {
        byte[] tokens = AccountCrypto.utf8("{\"access\":\"access-1\",\"refresh\":\"refresh-1\"}");
        saved = new JSONObject().put("version", 1).put("url", url).put("device", keys.deviceId).put("account", "acc_test")
                .put("state", "approved").put("server", server.toJson()).put("vaults", new JSONObject())
                .put("tokens", AccountCrypto.b64(AccountCrypto.seal(keys.publicKeys, tokens, "account-session",
                        AccountCrypto.utf8(url + "\0" + keys.deviceId))));
    }

    @Test
    public void whatAPersonTypes() throws Exception {
        for (String text : new String[]{"alicelabs.app", "Alicelabs.app", " https://alicelabs.app/ ", "https://alicelabs.app:443",
                "alicelabs.app/account", "https://alicelabs.app/account/", "https://account.alicelabs.app", NOW}) {
            assertEquals(text, NOW, AccountClient.typed(text));
        }
        assertEquals("https://alice.example.com", AccountClient.typed("https://alice.example.com"));
        assertEquals("https://alice.example.com", AccountClient.typed("alice.example.com"));
        assertEquals("https://alice.example.com:8443/x", AccountClient.typed("alice.example.com:8443/x/"));
        assertEquals("https://alicelabs.app.example.com", AccountClient.typed("https://alicelabs.app.example.com"));
        for (String text : new String[]{null, "", "alice", "my server", "http://alicelabs.app", "https://", "https://u:p@alicelabs.app"}) {
            try {
                fail(text + " was accepted as " + AccountClient.typed(text));
            } catch (AccountError expected) {
                assertEquals("bad_url", expected.code);
            }
        }
        assertEquals("", AccountClient.today(""));
    }

    @Test
    public void aSignInMovesFromEveryFormerAddress() throws Exception {
        for (String was : AccountClient.FORMER_SERVERS) {
            signedInAt(was);
            AccountClient a = at(was);
            assertEquals(NOW, a.url);
            assertEquals("access-1", a.accessToken());
            assertEquals("approved", a.state());
            assertEquals(NOW, saved.getString("url"));
            assertEquals("access-1", at(NOW).accessToken());
            String key = AccountCrypto.b64(new byte[32]);
            AliceLink join = AliceLink.parse("alice://join?s=" + was.replace(":", "%3A").replace("/", "%2F") + "&i=abcdefgh123&k=" + key + "&r=" + key);
            assertEquals(NOW, join.server);
        }
        String key = AccountCrypto.b64(new byte[32]);
        assertEquals(NOW, AliceLink.parse("alice://join?s=https%3A%2F%2Falicelabs.app%2Faccount&i=abcdefgh123&k=" + key + "&r=" + key).server);
    }

    @Test
    public void thePageIsNamedFromTheServersName() throws Exception {
        begun.put("link", "abcdefgh1234").put("path", "/account/signin").put("ends", 1);
        assertEquals("https://alicelabs.app/account/signin#abcdefgh1234", at(NOW).beginLink("signin").url);
        assertEquals(NOW + "/v1/link/begin", asked);
        assertEquals("https://alice.example:8443/account/signin#abcdefgh1234", at("https://alice.example:8443").beginLink("signin").url);
        begun.put("path", "/account");  // a server from before the page had an address of its own
        assertEquals("https://alice.example/account#abcdefgh1234", at("https://alice.example").beginLink("signin").url);
        for (String bad : new String[]{"", "account", "//evil.example", "/account//x", "/account/", "https://evil.example/account", "/a?x"}) {
            begun.put("path", bad);
            try {
                fail(bad + " was opened as " + at(NOW).beginLink("signin").url);
            } catch (AccountError expected) {
                assertTrue(expected.getMessage().contains("unexpected"));
            }
        }
    }

    @Test
    public void theProofCoversThePathWithoutTheServers() throws Exception {
        signedInAt(NOW);
        AccountClient a = at(NOW);
        a.useStreams((m, u, h, b, t) -> {
            assertEquals(NOW + "/v1/app/api/v1/sessions", u);
            try {
                AccountCrypto.verify(keys.publicKeys, "request", AccountCrypto.requestMessage("GET", "/v1/app/api/v1/sessions",
                        h.get("X-Alice-Time"), h.get("X-Alice-Nonce"), b), AccountCrypto.unb64(h.get("X-Alice-Proof")));
            } catch (AccountError e) {
                throw new AssertionError(e);
            }
            return new AccountClient.Stream(200, Collections.emptyMap(), new ByteArrayInputStream(new byte[0]), null);
        });
        a.open("GET", "/v1/app/api/v1/sessions", null, 1000).close();
    }

    @Test
    public void aSiteWithoutTheAccountServerEndsNoSignIn() throws Exception {
        signedInAt(NOW);
        String before = saved.toString();
        int[] status = {404};
        AccountClient a = new AccountClient(NOW, keys, "phone", "Test", store, (m, u, h, b, t) -> answer(status[0], "<!doctype html>"));
        for (int s : new int[]{404, 405, 403, 502}) {
            status[0] = s;
            try {
                fail("answered " + a.accountInfo());
            } catch (AccountError expected) {
                assertEquals("unreachable", expected.code);
            }
            try {
                fail("refreshed " + a.refresh(""));
            } catch (AccountError expected) {
                assertEquals("unreachable", expected.code);
            }
        }
        a.useStreams((m, u, h, b, t) -> new AccountClient.Stream(404, Collections.singletonMap("content-type", "text/html; charset=utf-8"),
                new ByteArrayInputStream(new byte[0]), null));
        try {
            fail("opened " + a.open("GET", "/v1/app/api/v1/sessions", null, 1000).status);
        } catch (AccountError expected) {
            assertEquals("unreachable", expected.code);
        }
        assertTrue(a.signedIn());
        assertEquals(before, saved.toString());
        AccountClient refused = new AccountClient(NOW, keys, "phone", "Test", store, (m, u, h, b, t) -> answer(401, "{\"error\":\"Sign in again.\"}"));
        assertFalse(refused.refresh(""));  // the server's own no
        assertFalse(refused.signedIn());
    }
}
