package com.hayatexe.alice;

import android.content.Context;
import android.net.Uri;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;

import com.hayatexe.alice.account.AccountClient;
import com.hayatexe.alice.account.AccountError;

import java.io.ByteArrayInputStream;
import java.io.FilterInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The bundled UI's chat with the ALICE account server's cloud (#1214 step 2, #1126), with every PC off.
 *
 * The page asks {@link AccountHome#CLOUD_ORIGIN}/api/v1/&lt;op&gt;, an address that exists nowhere; WebView hands those
 * requests to {@link #intercept}, which sends them over HTTPS to &lt;server&gt;/v1/app/api/v1/&lt;op&gt;, signed with this
 * phone's device keys (AccountClient.open, like every account call, with the access token and its refresh). The keys and
 * tokens never reach the page. An event stream is handed to the page as it arrives.
 *
 * Only the cloud chat's own operations are sent (hello, sessions, state, history, events, models; new, resume, send, stop, upload, session/delete, model, here, report); the
 * rest of the page's /api/ calls are answered by backend.js without a request. WebView shows no request body, so the page
 * puts a POST's body aside with AliceTunnel.stash and names it in the address (_ab), as assets/tunnel.js does for the PC.
 */
final class CloudWeb {
    static final String HOST = "cloud.alice.invalid";
    static final String API = "/api/v1/";
    /** What the server answers (alice/account/cloud_app.py PREFIX), after the server's address. */
    static final String SERVER_PREFIX = "/v1/app/api/v1/";
    static final String EVENTS_PATH = SERVER_PREFIX + "events";
    private static final Set<String> GET_OPS = new HashSet<>(Arrays.asList("hello", "sessions", "state", "history", "events", "models"));
    private static final Set<String> POST_OPS = new HashSet<>(Arrays.asList("new", "resume", "send", "stop", "upload", "session/delete", "model", "here", "report"));
    /** The largest the server takes: a message with four pictures of 700 KB as base64, or a piece of a file (cloud_app.py). */
    static final int MAX_BODY = 4 * 1024 * 1024;
    private static final String BODY_PARAM = "_ab";
    private static final Map<Integer, String> REASONS = new HashMap<>();

    static {
        REASONS.put(200, "OK");
        REASONS.put(204, "No Content");
        REASONS.put(400, "Bad Request");
        REASONS.put(401, "Unauthorized");
        REASONS.put(403, "Forbidden");
        REASONS.put(404, "Not Found");
        REASONS.put(405, "Method Not Allowed");
        REASONS.put(409, "Conflict");
        REASONS.put(413, "Payload Too Large");
        REASONS.put(429, "Too Many Requests");
        REASONS.put(500, "Internal Server Error");
        REASONS.put(502, "Bad Gateway");
        REASONS.put(503, "Service Unavailable");
        REASONS.put(504, "Gateway Timeout");
    }

    /** One accepted request: what to sign and send, and the name of its body put aside by the page. */
    static final class Route {
        final String op;
        final String path;
        final String bodyId;

        Route(String op, String path, String bodyId) {
            this.op = op;
            this.path = path;
            this.bodyId = bodyId;
        }
    }

    private final Context c;
    private final TunnelWeb.Bodies bodies;

    CloudWeb(Context c, TunnelWeb.Bodies bodies) {
        this.c = c.getApplicationContext();
        this.bodies = bodies;
    }

    static boolean ours(Uri u) {
        return u != null && "https".equals(u.getScheme()) && HOST.equals(u.getHost());
    }

    /**
     * The path to sign and send for a page request, or null when it isn't one of the cloud chat's operations:
     * method + encoded path + encoded query as the page sent them. The page's body name (_ab) is taken out of the query;
     * the rest goes to the server unchanged (it checks it and the signature covers it).
     */
    static Route route(String method, String encodedPath, String encodedQuery) {
        if (method == null || encodedPath == null || !encodedPath.startsWith(API)) return null;
        String op = encodedPath.substring(API.length());
        boolean post = method.equals("POST");
        if (!(post ? POST_OPS : method.equals("GET") ? GET_OPS : new HashSet<String>()).contains(op)) return null;
        StringBuilder rest = new StringBuilder();
        String bodyId = null;
        if (encodedQuery != null && !encodedQuery.isEmpty()) {
            for (String part : encodedQuery.split("&", -1)) {
                if (part.startsWith(BODY_PARAM + "=")) {
                    if (bodyId != null) return null;
                    bodyId = part.substring(BODY_PARAM.length() + 1);
                } else {
                    if (rest.length() > 0) rest.append('&');
                    rest.append(part);
                }
            }
        }
        if (post && rest.length() > 0) return null;  // the server takes a POST's arguments from its body only
        if (!post && bodyId != null) return null;
        return new Route(op, SERVER_PREFIX + op + (rest.length() > 0 ? "?" + rest : ""), bodyId);
    }

    static boolean allowed(String origin) {
        return origin == null || PhoneUi.ORIGIN.equals(origin);
    }

    /** null: not a cloud request, WebView loads it as usual. */
    WebResourceResponse intercept(WebResourceRequest r) {
        Uri u = r.getUrl();
        if (!ours(u)) return null;
        String method = r.getMethod() == null ? "GET" : r.getMethod().toUpperCase(Locale.ROOT);
        String origin = header(r.getRequestHeaders(), "Origin");
        // Only the bundled UI of this app may use the phone's account. A cross-origin fetch carries its origin: another
        // page's (the PC's own page, a frame) is refused. WebView may leave the header out; the only pages this app opens
        // are ALICE's own, so a request without one is let through.
        if (!allowed(origin)) return json(403, "{\"ok\":false,\"error\":\"Not allowed.\"}");
        if (method.equals("OPTIONS")) return preflight();
        Route route = route(method, u.getEncodedPath(), u.getEncodedQuery());
        if (route == null) return json(404, "{\"ok\":false,\"error\":\"Not found.\"}");
        if (!AccountHome.cloud(c)) return json(503, "{\"ok\":false,\"error\":\"The phone isn't set to the cloud.\"}");
        byte[] body = null;
        if (method.equals("POST")) {
            body = route.bodyId == null ? new byte[0] : bodies.take(route.bodyId);
            if (body == null) return json(400, "{\"ok\":false,\"error\":\"The request's body was lost on the way. Try again.\"}");
            if (body.length > MAX_BODY) return json(413, "{\"ok\":false,\"error\":\"The message is too large.\"}");
        }
        boolean events = route.op.equals("events");
        try {
            AccountClient a = AccountHome.client(c);
            if (!a.signedIn() || !"approved".equals(a.state())) {
                return json(401, "{\"ok\":false,\"error\":\"This phone isn't signed in to the ALICE account.\"}");
            }
            // The server pings an open stream every 10 s: a quiet minute means the connection is gone.
            AccountClient.Stream s = a.open(method, route.path, body, events ? 60_000 : 30_000);
            return answer(s, events);
        } catch (AccountError | RuntimeException e) {
            // Can't reach the account server: the page treats 502 as "not connected" and keeps the message in its outbox.
            return json(502, "{\"ok\":false,\"error\":" + quote(e.getMessage() == null ? "The cloud couldn't be reached." : e.getMessage()) + "}");
        }
    }

    /** A cloud chat's event stream for the page (LiveEvents); null when it isn't the bundled UI asking for one. */
    LiveEvents.Source events(Uri u, String origin, String lastId) throws AccountError {
        if (!ours(u) || !PhoneUi.ORIGIN.equals(origin) || !AccountHome.cloud(c)) return null;
        Route route = route("GET", u.getEncodedPath(), u.getEncodedQuery());
        if (route == null || !route.op.equals("events")) return null;
        AccountClient a = AccountHome.client(c);
        if (!a.signedIn() || !"approved".equals(a.state())) return null;
        AccountClient.Stream s = a.open("GET", route.path, null, 60_000);
        if (s.status != 200) {
            s.close();
            return null;
        }
        return new LiveEvents.Source(s.body, s::close);
    }

    private static WebResourceResponse answer(AccountClient.Stream s, boolean events) {
        String type = events ? "text/event-stream" : "application/json";
        Map<String, String> h = cors();
        for (Map.Entry<String, String> e : s.headers.entrySet()) {
            String k = e.getKey().toLowerCase(Locale.ROOT);
            if (k.equals("content-type") && !events) type = e.getValue();
            if (k.equals("x-alice-api-version")) h.put(e.getKey(), e.getValue());
        }
        int status = s.status;
        if (status < 100 || status > 599 || (status >= 300 && status < 400)) status = 502;  // no redirects, ever
        if (events && status != 200) {
            s.close();
            return json(status == 429 ? 429 : 502, "{\"ok\":false,\"error\":\"The event stream isn't available.\"}");
        }
        String mime = type, charset = null;
        int semi = type.indexOf(';');
        if (semi >= 0) {
            mime = type.substring(0, semi).trim();
            int cs = type.toLowerCase(Locale.ROOT).indexOf("charset=");
            if (cs >= 0) charset = type.substring(cs + 8).replace("\"", "").trim();
        }
        if (charset == null && (mime.startsWith("text/") || mime.equals("application/json"))) charset = "utf-8";
        // WebView closes the stream when the page's EventSource does: that ends the call.
        InputStream body = new FilterInputStream(s.body) {
            @Override
            public void close() throws IOException {
                s.close();
            }
        };
        String reason = REASONS.get(status);
        return new WebResourceResponse(mime, charset, status, reason == null ? "Status " + status : reason, h, body);
    }

    private static Map<String, String> cors() {
        Map<String, String> h = new LinkedHashMap<>();
        h.put("Access-Control-Allow-Origin", PhoneUi.ORIGIN);
        h.put("Vary", "Origin");
        h.put("Cache-Control", "no-store");
        return h;
    }

    private static WebResourceResponse preflight() {
        Map<String, String> h = cors();
        h.put("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
        h.put("Access-Control-Allow-Headers", "Content-Type");
        h.put("Access-Control-Max-Age", "600");
        return new WebResourceResponse("text/plain", "utf-8", 204, "No Content", h, new ByteArrayInputStream(new byte[0]));
    }

    private static WebResourceResponse json(int status, String text) {
        String reason = REASONS.get(status);
        return new WebResourceResponse("application/json", "utf-8", status, reason == null ? "Error" : reason, cors(),
                new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)));
    }

    private static String header(Map<String, String> headers, String name) {
        if (headers == null) return null;
        for (Map.Entry<String, String> e : headers.entrySet()) if (e.getKey().equalsIgnoreCase(name)) return e.getValue();
        return null;
    }

    static String quote(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (int i = 0; i < s.length(); i++) {
            char ch = s.charAt(i);
            if (ch == '"' || ch == '\\') b.append('\\').append(ch);
            else if (ch < 0x20) b.append(String.format(Locale.ROOT, "\\u%04x", (int) ch));
            else b.append(ch);
        }
        return b.append('"').toString();
    }
}
