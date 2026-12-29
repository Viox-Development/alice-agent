package com.hayatexe.alice;

import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.webkit.WebView;

import androidx.webkit.JavaScriptReplyProxy;
import androidx.webkit.WebMessageCompat;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.io.Reader;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;

/**
 * The page's event streams over the ALICE account (#1834). WebView reads an intercepted answer's InputStream until a buffer
 * of about 64 KB is full before the page gets any of it, so a short answer stayed on the phone until much more had come.
 * Event streams take another way: assets/events.js stands in for EventSource at the account's two addresses, and what
 * arrives is handed to it here, message by message, as it comes.
 *
 * The page sends {"open": id, "url": address, "last": last event id} and {"close": id}; it gets {"id", "t": "open"},
 * {"id", "t": "data", "d": text} and {"id", "t": "end"}, or {"id", "t": "fail"} when there is no stream to be had.
 */
final class LiveEvents implements WebViewCompat.WebMessageListener {
    static final String ASSET = "events.js";
    private static final String TAG = "AliceLiveEvents";

    /** An open stream: what to read, and how to give it up. */
    static final class Source {
        final InputStream body;
        final Runnable close;

        Source(InputStream body, Runnable close) {
            this.body = body;
            this.close = close;
        }
    }

    /** Opens the stream of an address the page asked for, or throws; null: not an address this one knows. */
    interface Opener { Source open(Uri url, String origin, String lastId) throws Exception; }

    /** Where the pieces go. false: nobody listens any more. */
    interface Sink { boolean data(String text); }

    private static final class Running {
        volatile Source source;
        volatile boolean closed;

        void close() {
            closed = true;
            Source s = source;
            if (s != null) s.close.run();
        }
    }

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final Map<String, Running> running = new ConcurrentHashMap<>();
    private final Opener[] openers;

    LiveEvents(Opener... openers) { this.openers = openers; }

    /** Offer it to ALICE's own pages. A WebView without this feature keeps its own EventSource, which gets its events late:
     *  the page notices that nothing comes and reads the chat again every few seconds (m.js watchStream). */
    void attach(WebView web) {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) {
            Log.w(TAG, "this WebView can't hand events to the page: they come late over the account");
            return;
        }
        WebViewCompat.addWebMessageListener(web, "AliceEvents", new HashSet<>(Arrays.asList(PhoneUi.ORIGIN, AccountHome.ORIGIN)), this);
    }

    @Override
    public void onPostMessage(WebView view, WebMessageCompat message, Uri origin, boolean mainFrame, JavaScriptReplyProxy page) {
        if (!mainFrame) return;
        try {
            JSONObject m = new JSONObject(String.valueOf(message.getData()));
            String id = m.optString("close");
            if (!id.isEmpty()) {
                Running r = running.remove(id);
                if (r != null) new Thread(r::close, "alice-events-close").start();  // it may tell the PC to stop
                return;
            }
            id = m.optString("open");
            if (id.isEmpty() || id.length() > 64 || running.containsKey(id)) return;
            Running r = new Running();
            running.put(id, r);
            String of = id;
            Uri url = Uri.parse(m.optString("url"));
            String last = m.optString("last");
            new Thread(() -> run(r, of, url, String.valueOf(origin), last, page), "alice-events").start();
        } catch (JSONException e) {
            Log.w(TAG, "not a message of the page's", e);
        }
    }

    private void run(Running r, String id, Uri url, String origin, String last, JavaScriptReplyProxy page) {
        String end = "fail";
        try {
            Source s = null;
            for (Opener o : openers) if (s == null) s = o.open(url, origin, last);
            if (s != null) {
                r.source = s;
                end = "end";
                try {
                    if (!r.closed) {
                        say(page, id, "open", null);
                        pump(s.body, text -> {
                            if (!r.closed) say(page, id, "data", text);
                            return !r.closed;
                        });
                    }
                } finally {
                    s.close.run();
                }
            }
        } catch (Exception e) {  // the connection ended: the page opens it again
            Log.i(TAG, "the event stream ended: " + e.getMessage());
        } finally {
            running.remove(id);
            if (!r.closed) say(page, id, end, null);
        }
    }

    /** Hands on the text of a stream as it comes: a read gives what is there and never waits for more. */
    static void pump(InputStream in, Sink out) throws IOException {
        Reader r = new InputStreamReader(in, StandardCharsets.UTF_8);
        char[] buf = new char[16384];
        int n;
        while ((n = r.read(buf)) >= 0) {
            if (n > 0 && !out.data(new String(buf, 0, n))) return;
        }
    }

    private void say(JavaScriptReplyProxy page, String id, String what, String text) {
        String m;
        try {
            JSONObject o = new JSONObject().put("id", id).put("t", what);
            if (text != null) o.put("d", text);
            m = o.toString();
        } catch (JSONException e) {
            return;
        }
        ui.post(() -> {
            try {
                page.postMessage(m);
            } catch (RuntimeException e) {
                Log.i(TAG, "the page is gone");
            }
        });
    }

    /** The app closes: let go of every stream. */
    void stop() {
        for (Running r : running.values()) new Thread(r::close, "alice-events-close").start();
        running.clear();
    }
}
