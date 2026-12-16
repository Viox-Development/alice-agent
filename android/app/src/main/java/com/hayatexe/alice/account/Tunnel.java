package com.hayatexe.alice.account;

import static com.hayatexe.alice.account.AccountCrypto.utf8;

import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.HashMap;
import java.util.Iterator;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;

import org.json.JSONException;
import org.json.JSONObject;

/**
 * HTTP requests to one of the account's PCs through the gateway: what alice/app/gatewaybridge.py answers on the PC.
 * The phone's side of account.js's Tunnel, in Java so the app's page and its background notifications share one
 * sign-in and one poller (the server hands each envelope out once, so only one part of the app may poll).
 *
 * request() blocks until the PC's answer starts and gives its status, headers and a body stream that keeps giving
 * bytes as they arrive (an event stream does until close()).
 */
public final class Tunnel {
    private static final byte[] EOF = new byte[0];
    private static final int HEAD_WAIT_S = 120;

    public final AccountClient client;
    public final String pc;
    private final Map<String, Pending> open = new HashMap<>();
    private Thread poller;
    private volatile int refused;
    /** How long to wait between polls after an error, in seconds; tests make it short. */
    long backoffStart = 1;

    public Tunnel(AccountClient client, String pc) {
        this.client = client;
        this.pc = pc;
    }

    public int refused() { return refused; }

    /** The PC's answer: status and headers, and the body as it arrives. close() stops it on the PC too. */
    public final class Response {
        public final int status;
        public final Map<String, String> headers;
        public final InputStream body;
        private final Pending pending;

        Response(Pending p) {
            pending = p;
            status = p.status;
            headers = p.headers;
            body = new Body(p);
        }

        public void close() { cancel(pending); }

        /** Give up on the body (and stop it on the PC) when no part of it arrives for this long; 0 waits forever.
         *  The PC's event stream sends a keep-alive line every 15 s, so a quiet minute means the PC is gone. */
        public Response idle(long seconds) {
            ((Body) body).idleNanos = TimeUnit.SECONDS.toNanos(seconds);
            return this;
        }

        public String text() throws IOException {
            return new String(AccountClient.readAll(body, 64 * 1024 * 1024), StandardCharsets.UTF_8);
        }
    }

    /** One request waiting for its answer: the parts in order, whatever order they come in. */
    final class Pending {
        final String rid;
        final LinkedBlockingQueue<byte[]> queue = new LinkedBlockingQueue<>();
        final Map<Long, JSONObject> parts = new TreeMap<>();
        final Object headLock = new Object();
        long next;
        boolean ended;
        boolean headDone;
        int status;
        Map<String, String> headers = new HashMap<>();
        volatile Exception error;

        Pending(String rid) { this.rid = rid; }

        synchronized void take(JSONObject r) {
            Object n = r.opt("n");
            if (!(n instanceof Integer || n instanceof Long) || ((Number) n).longValue() < next
                    || parts.containsKey(((Number) n).longValue()) || ended) {
                return;
            }
            long at = ((Number) n).longValue();
            if (at == 0) {
                status = r.optInt("s", 502);
                JSONObject h = r.optJSONObject("h");
                if (h != null) {
                    for (Iterator<String> it = h.keys(); it.hasNext(); ) {
                        String k = it.next();
                        headers.put(k, h.optString(k));
                    }
                }
                synchronized (headLock) {
                    headDone = true;
                    headLock.notifyAll();
                }
            }
            parts.put(at, r);
            while (parts.containsKey(next)) {
                JSONObject p = parts.remove(next);
                next++;
                String b = p.optString("b");
                if (!b.isEmpty()) {
                    try {
                        queue.add(Base64.getDecoder().decode(b));
                    } catch (IllegalArgumentException e) {
                        fail(new IOException("damaged answer from the PC"));
                        return;
                    }
                }
                if (p.optBoolean("end")) {
                    end();
                    return;
                }
            }
        }

        synchronized void end() {
            if (ended) return;
            ended = true;
            queue.add(EOF);
            forget(rid);
        }

        void fail(Exception e) {
            error = e;
            synchronized (headLock) {
                headLock.notifyAll();
            }
            end();
        }
    }

    private final class Body extends InputStream {
        private final Pending p;
        private byte[] chunk = new byte[0];
        private int at;
        private boolean done;
        volatile long idleNanos;

        Body(Pending p) { this.p = p; }

        @Override
        public int read() throws IOException {
            byte[] one = new byte[1];
            int n = read(one, 0, 1);
            return n < 0 ? -1 : one[0] & 255;
        }

        @Override
        public int read(byte[] b, int off, int len) throws IOException {
            if (len == 0) return 0;
            while (at >= chunk.length) {
                if (done) return -1;
                byte[] next;
                try {
                    long idle = idleNanos;
                    next = idle > 0 ? p.queue.poll(idle, TimeUnit.NANOSECONDS) : p.queue.take();
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IOException("interrupted");
                }
                if (next == null) {
                    cancel(p);
                    done = true;
                    throw new IOException("The PC stopped answering.");
                }
                if (next == EOF) {
                    done = true;
                    if (p.error != null) throw new IOException(p.error.getMessage());
                    return -1;
                }
                chunk = next;
                at = 0;
            }
            int n = Math.min(len, chunk.length - at);
            System.arraycopy(chunk, at, b, off, n);
            at += n;
            return n;
        }

        @Override
        public int available() { return chunk.length - at; }

        @Override
        public void close() { cancel(p); }
    }

    private synchronized void forget(String rid) { open.remove(rid); }

    private void cancel(Pending p) {
        boolean wasOpen;
        synchronized (p) {
            wasOpen = !p.ended;
            p.end();
        }
        if (!wasOpen) return;
        try {
            client.send(pc, "stop", utf8(new JSONObject().put("rid", p.rid).toString()));
        } catch (AccountError | JSONException ignored) {
            // the PC stops it on its own once nobody polls for it
        }
    }

    /** Send a request to the PC and wait for its answer to start. headers and body as the PC's phone server gets
     * them; path starts with "/". */
    public Response request(String method, String path, Map<String, String> headers, byte[] body)
            throws AccountError, IOException {
        String rid = AccountCrypto.b64(AccountCrypto.random(12));
        Pending p = new Pending(rid);
        synchronized (this) {
            open.put(rid, p);
        }
        try {
            JSONObject h = new JSONObject();
            if (headers != null) for (Map.Entry<String, String> e : headers.entrySet()) h.put(e.getKey(), e.getValue());
            JSONObject req = new JSONObject().put("rid", rid).put("m", method).put("p", path).put("h", h)
                    .put("b", Base64.getEncoder().encodeToString(body == null ? new byte[0] : body));
            client.send(pc, "message", utf8(req.toString()));
        } catch (AccountError | RuntimeException e) {
            forget(rid);
            throw e;
        } catch (JSONException e) {
            forget(rid);
            throw new IllegalStateException(e);
        }
        ensurePoller();
        long until = System.nanoTime() + TimeUnit.SECONDS.toNanos(HEAD_WAIT_S);
        synchronized (p.headLock) {
            while (!p.headDone && p.error == null) {
                long left = until - System.nanoTime();
                if (left <= 0) {
                    cancel(p);
                    throw new IOException("The PC didn't answer.");
                }
                try {
                    p.headLock.wait(TimeUnit.NANOSECONDS.toMillis(left) + 1);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    cancel(p);
                    throw new IOException("interrupted");
                }
            }
        }
        if (!p.headDone) {
            Exception e = p.error;
            if (e instanceof AccountError) throw (AccountError) e;
            throw new IOException(e == null ? "The PC didn't answer." : e.getMessage());
        }
        return new Response(p);
    }

    private synchronized void ensurePoller() {
        if (poller != null && poller.isAlive()) return;
        poller = new Thread(this::poll, "account-tunnel");
        poller.setDaemon(true);
        poller.start();
    }

    private void poll() {
        long wait = backoffStart;
        while (true) {
            synchronized (this) {
                if (open.isEmpty()) {
                    poller = null;
                    return;
                }
            }
            try {
                int[] bad = {0};
                for (Envelope.Opened o : client.receive(15, bad)) {
                    if (!o.sender.equals(pc) || !o.kind.equals("reply")) continue;
                    JSONObject r;
                    try {
                        r = new JSONObject(new String(o.payload, StandardCharsets.UTF_8));
                    } catch (JSONException e) {
                        continue;
                    }
                    Pending p;
                    synchronized (this) {
                        p = open.get(r.optString("rid"));
                    }
                    if (p != null) p.take(r);
                }
                refused += bad[0];
                wait = backoffStart;
            } catch (AccountError e) {
                if (e.status == 401 || e.status == 403) {
                    failAll(e);
                    synchronized (this) {
                        poller = null;
                    }
                    return;
                }
                sleep(wait);
                wait = Math.min(wait * 2, 30);
            } catch (RuntimeException e) {
                failAll(e);
                synchronized (this) {
                    poller = null;
                }
                return;
            }
        }
    }

    private void failAll(Exception e) {
        Pending[] all;
        synchronized (this) {
            all = open.values().toArray(new Pending[0]);
            open.clear();
        }
        for (Pending p : all) p.fail(e);
    }

    private static void sleep(long seconds) {
        try {
            Thread.sleep(seconds * 1000);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }
}
