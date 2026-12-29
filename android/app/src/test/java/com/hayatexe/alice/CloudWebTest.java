package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertNotNull;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

public class CloudWebTest {
    @Test
    public void everyOperationOfTheCloudChatIsRouted() {
        for (String op : new String[]{"hello", "sessions", "state", "history", "events", "models"}) {
            CloudWeb.Route r = CloudWeb.route("GET", "/api/v1/" + op, null);
            assertNotNull(op, r);
            assertEquals("/v1/app/api/v1/" + op, r.path);
            assertNull(r.bodyId);
        }
        for (String op : new String[]{"new", "resume", "send", "stop", "upload", "session/delete", "model", "here", "report"}) {
            CloudWeb.Route r = CloudWeb.route("POST", "/api/v1/" + op, "_ab=c1-x");
            assertNotNull(op, r);
            assertEquals("/v1/app/api/v1/" + op, r.path);
            assertEquals("c1-x", r.bodyId);
        }
    }

    @Test
    public void aBodyMayBeAsLargeAsTheServerTakes() {
        assertTrue(CloudWeb.MAX_BODY >= 4 * (700 * 1024 * 4 / 3 + 64) + 64 * 1024);  // four pictures (cloud_app.py MAX_SEND_BODY)
        assertTrue(CloudWeb.MAX_BODY >= 700_000 * 4 / 3 + 4096);                     // a piece of a file (MAX_UPLOAD_BODY)
    }

    @Test
    public void theQueryGoesToTheServerAsTheSignatureCoversIt() {
        CloudWeb.Route r = CloudWeb.route("GET", "/api/v1/history", "brief=1&sid=0123456789abcdef0123456789abcdef");
        assertEquals("/v1/app/api/v1/history?brief=1&sid=0123456789abcdef0123456789abcdef", r.path);
        assertEquals("/v1/app/api/v1/events?sid=ab", CloudWeb.route("GET", "/api/v1/events", "sid=ab").path);
    }

    @Test
    public void nothingElseIsSent() {
        assertNull(CloudWeb.route("GET", "/api/v1/projects", null));
        assertNull(CloudWeb.route("POST", "/api/v1/hello", null));      // wrong method for the operation
        assertNull(CloudWeb.route("GET", "/api/v1/send", null));
        assertNull(CloudWeb.route("DELETE", "/api/v1/new", null));
        assertNull(CloudWeb.route("GET", "/api/state", null));          // not the versioned API
        assertNull(CloudWeb.route("GET", "/api/v1/", null));
        assertNull(CloudWeb.route("GET", "/api/v1/../v1/accounts", null));
        assertNull(CloudWeb.route("GET", "/other/api/v1/hello", null));
        assertNull(CloudWeb.route(null, "/api/v1/hello", null));
        assertNull(CloudWeb.route("GET", null, null));
    }

    @Test
    public void aPostCarriesItsArgumentsInTheBodyOnly() {
        assertNull(CloudWeb.route("POST", "/api/v1/send", "sid=1&_ab=c1"));
        assertNull(CloudWeb.route("GET", "/api/v1/state", "_ab=c1"));       // a GET has no body to name
        assertNull(CloudWeb.route("POST", "/api/v1/send", "_ab=c1&_ab=c2"));
    }

    @Test
    public void onlyTheBundledUiMayUseTheAccount() {
        assertTrue(CloudWeb.allowed("https://appassets.androidplatform.net"));
        assertTrue(CloudWeb.allowed(null));  // WebView may not pass the header
        assertFalse(CloudWeb.allowed("null"));
        assertFalse(CloudWeb.allowed("http://192.168.1.24:8765"));
        assertFalse(CloudWeb.allowed("https://appassets.androidplatform.net.evil.example"));
    }

    @Test
    public void textInTheErrorIsEscaped() {
        assertEquals("\"a\\\"b\\\\c\\u000a\"", CloudWeb.quote("a\"b\\c\n"));
    }
}
