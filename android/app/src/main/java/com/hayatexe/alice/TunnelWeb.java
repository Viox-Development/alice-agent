package com.hayatexe.alice;

import android.content.Context;
import android.net.Uri;
import android.webkit.JavascriptInterface;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;

import com.hayatexe.alice.account.AccountError;
import com.hayatexe.alice.account.Tunnel;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.SequenceInputStream;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.zip.GZIPInputStream;

/**
 * The page's requests to {@link AccountHome#ORIGIN}, sent to the PC through the account tunnel.
 *
 * WebView hands shouldInterceptRequest the method, address and headers of each request, but never its body. So
 * assets/tunnel.js, which the PC's page loads first, puts every request body here through {@link Bodies#stash}
 * and names it in an X-Alice-Body header; the request is then matched with its body here. The script is served by
 * the app itself, from the page's own address, which is what the page's Content-Security-Policy allows.
 */
final class TunnelWeb {
    static final String SCRIPT_PATH = "/_alice/tunnel.js";
    /** Headers the browser adds that mean nothing to the PC, or that the PC sets itself (the phone key). */
    private static final Set<String> DROP = new HashSet<>(Arrays.asList("origin", "referer", "cookie", "host", "x-alice-token",
            "x-alice-body", "accept-encoding", "connection", "content-length",
            // The PC would answer 304 to these, which an intercepted request can't be given: WebView then got an error in
            // place of the file, and the page came up without its styles and scripts (#1836).
            "if-none-match", "if-modified-since"));
    private static final Map<String, String> REASONS = new HashMap<>();

    static {
        REASONS.put("200", "OK");
        REASONS.put("201", "Created");
        REASONS.put("204", "No Content");
        REASONS.put("206", "Partial Content");
        REASONS.put("400", "Bad Request");
        REASONS.put("401", "Unauthorized");
        REASONS.put("403", "Forbidden");
        REASONS.put("404", "Not Found");
        REASONS.put("413", "Payload Too Large");
        REASONS.put("500", "Internal Server Error");
        REASONS.put("502", "Bad Gateway");
        REASONS.put("503", "Service Unavailable");
        REASONS.put("504", "Gateway Timeout");
    }

    private final Context c;
    final Bodies bodies = new Bodies();

    TunnelWeb(Context c) { this.c = c.getApplicationContext(); }

    static boolean ours(Uri u) {
        return u != null && "https".equals(u.getScheme()) && AccountHome.HOST.equals(u.getHost());
    }

    /** The request bodies the page set aside for its next requests (tunnel.js). */
    static final class Bodies {
        /** All waiting bodies together may hold this much; a page that goes over gets its oldest ones dropped. */
        private static final long LIMIT = 64L * 1024 * 1024;
        private static final long MAX_AGE_MS = 120_000;
        private final LinkedHashMap<String, byte[]> waiting = new LinkedHashMap<>();
        private final Map<String, Long> when = new HashMap<>();
        private long size;

        @JavascriptInterface
        public boolean stash(String id, String base64) {
            if (id == null || base64 == null || id.length() > 64) return false;
            byte[] b;
            try {
                b = Base64.getDecoder().decode(base64);
            } catch (IllegalArgumentException e) {
                return false;
            }
            if (b.length > LIMIT) return false;
            synchronized (this) {
                long now = System.currentTimeMillis();
                Iterator<Map.Entry<String, byte[]>> it = waiting.entrySet().iterator();
                while (it.hasNext()) {
                    Map.Entry<String, byte[]> e = it.next();
                    Long t = when.get(e.getKey());
                    if (size + b.length <= LIMIT && t != null && now - t < MAX_AGE_MS) break;
                    size -= e.getValue().length;
                    when.remove(e.getKey());
                    it.remove();
                }
                byte[] old = waiting.put(id, b);
                if (old != null) size -= old.length;
                when.put(id, now);
                size += b.length;
            }
            return true;
        }

        synchronized byte[] take(String id) {
            byte[] b = waiting.remove(id);
            when.remove(id);
            if (b != null) size -= b.length;
            return b;
        }
    }

    /** null: not the tunnel's request, WebView loads it as usual. */
    WebResourceResponse intercept(WebResourceRequest r, Runnable mainFrameFailed) {
        Uri u = r.getUrl();
        if (!ours(u)) return null;
        String path = u.getEncodedPath() == null || u.getEncodedPath().isEmpty() ? "/" : u.getEncodedPath();
        if (SCRIPT_PATH.equals(path)) return script();
        if (u.getEncodedQuery() != null) path += "?" + u.getEncodedQuery();
        Map<String, String> headers = passedOn(r.getRequestHeaders());
        String bodyId = null;
        for (Map.Entry<String, String> e : r.getRequestHeaders().entrySet()) if (e.getKey().equalsIgnoreCase("x-alice-body")) bodyId = e.getValue();
        byte[] body = bodyId == null ? null : bodies.take(bodyId);
        String method = r.getMethod() == null ? "GET" : r.getMethod().toUpperCase(Locale.ROOT);
        if (bodyId != null && body == null) return plain(400, "The request's body was lost on the way. Try again.");
        try {
            Tunnel.Response res = AccountHome.tunnel(c).request(method, path, headers, body).idle(90);
            return answer(res, r.isForMainFrame());
        } catch (AccountError | IOException | RuntimeException e) {
            if (r.isForMainFrame() && mainFrameFailed != null) mainFrameFailed.run();
            return plain(502, e.getMessage() == null ? "The computer couldn't be reached." : e.getMessage());
        }
    }

    /** The headers of a page's request that go to the PC. */
    static Map<String, String> passedOn(Map<String, String> sent) {
        Map<String, String> headers = new LinkedHashMap<>();
        for (Map.Entry<String, String> e : sent.entrySet()) {
            if (!DROP.contains(e.getKey().toLowerCase(Locale.ROOT))) headers.put(e.getKey(), e.getValue());
        }
        return headers;
    }

    /** The PC's event stream for the page (LiveEvents); null when it isn't the PC's page asking for one. */
    LiveEvents.Source events(Uri u, String origin, String lastId) throws AccountError, IOException {
        if (!ours(u) || !AccountHome.ORIGIN.equals(origin) || !"/api/events".equals(u.getEncodedPath())) return null;
        Map<String, String> headers = new HashMap<>();
        headers.put("Accept", "text/event-stream");
        if (!lastId.isEmpty()) headers.put("Last-Event-ID", lastId);
        String path = u.getEncodedPath() + (u.getEncodedQuery() == null ? "" : "?" + u.getEncodedQuery());
        Tunnel.Response res = AccountHome.tunnel(c).request("GET", path, headers, null).idle(90);
        if (res.status != 200) {
            res.close();
            return null;
        }
        return new LiveEvents.Source(res.body, res::close);
    }

    private WebResourceResponse answer(Tunnel.Response res, boolean mainFrame) throws IOException {
        Map<String, String> h = new LinkedHashMap<>();
        String type = "application/octet-stream";
        String encoding = null;
        for (Map.Entry<String, String> e : res.headers.entrySet()) {
            String k = e.getKey().toLowerCase(Locale.ROOT);
            if (k.equals("content-type")) type = e.getValue();
            else if (k.equals("content-encoding")) encoding = e.getValue();
            if (k.equals("content-length") || k.equals("transfer-encoding") || k.equals("connection")) continue;
            h.put(e.getKey(), e.getValue());
        }
        InputStream body = res.body;
        boolean html = type.toLowerCase(Locale.ROOT).startsWith("text/html");
        if (encoding != null && encoding.toLowerCase(Locale.ROOT).contains("gzip")) {
            body = new GZIPInputStream(body);
            h.keySet().removeIf(k -> k.equalsIgnoreCase("content-encoding"));
        }
        if (html && mainFrame) {
            String page;
            try (InputStream in = body) {
                page = new String(readAll(in), StandardCharsets.UTF_8);
            } finally {
                res.close();
            }
            body = new ByteArrayInputStream(withScript(page).getBytes(StandardCharsets.UTF_8));
        }
        int status = res.status;
        if (status >= 300 && status < 400) status = 502;  // WebResourceResponse can't redirect; the PC doesn't either
        if (status < 100 || status > 599) status = 502;
        String mime = type, charset = null;
        int semi = type.indexOf(';');
        if (semi >= 0) {
            mime = type.substring(0, semi).trim();
            int cs = type.toLowerCase(Locale.ROOT).indexOf("charset=");
            if (cs >= 0) charset = type.substring(cs + 8).replace("\"", "").trim();
        }
        String reason = REASONS.get(String.valueOf(status));
        return new WebResourceResponse(mime, charset, status, reason == null ? "Status " + status : reason, h, body);
    }

    /** tunnel.js goes in first, before the page's own scripts, so their first requests already carry their bodies. */
    static String withScript(String page) {
        String tag = "<script src=\"" + SCRIPT_PATH + "\"></script>";
        int head = page.toLowerCase(Locale.ROOT).indexOf("<head");
        if (head >= 0) {
            int end = page.indexOf('>', head);
            if (end >= 0) return page.substring(0, end + 1) + tag + page.substring(end + 1);
        }
        return tag + page;
    }

    private WebResourceResponse script() {
        try {
            InputStream in = new SequenceInputStream(c.getAssets().open("tunnel.js"), c.getAssets().open(LiveEvents.ASSET));
            Map<String, String> h = new HashMap<>();
            h.put("Cache-Control", "no-store");
            h.put("X-Content-Type-Options", "nosniff");
            return new WebResourceResponse("text/javascript", "utf-8", 200, "OK", h, in);
        } catch (IOException e) {
            return plain(500, "tunnel.js is missing from the app.");
        }
    }

    private static WebResourceResponse plain(int status, String text) {
        Map<String, String> h = new HashMap<>();
        h.put("Cache-Control", "no-store");
        String reason = REASONS.get(String.valueOf(status));
        return new WebResourceResponse("text/plain", "utf-8", status, reason == null ? "Error" : reason, h,
                new ByteArrayInputStream(text.getBytes(StandardCharsets.UTF_8)));
    }

    static byte[] readAll(InputStream in) throws IOException {
        ByteArrayOutputStream b = new ByteArrayOutputStream();
        byte[] buf = new byte[16384];
        int n;
        while ((n = in.read(buf)) > 0) {
            b.write(buf, 0, n);
            if (b.size() > 32 * 1024 * 1024) throw new IOException("The page is too large.");
        }
        return b.toByteArray();
    }
}
