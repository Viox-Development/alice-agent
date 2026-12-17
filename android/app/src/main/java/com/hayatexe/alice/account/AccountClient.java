package com.hayatexe.alice.account;

import static com.hayatexe.alice.account.AccountCrypto.b64;
import static com.hayatexe.alice.account.AccountCrypto.unb64;
import static com.hayatexe.alice.account.AccountCrypto.utf8;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * This phone's sign-in to the ALICE account server: the phone's side of alice/account/client.py, for what the phone
 * does (sign in, wait for a PC to approve it, check the signed device list, and send and receive envelopes through
 * the gateway). Safe to use from several threads.
 *
 * The session (tokens, the server's pinned keys, the pinned device log) is kept through Store; the tokens are sealed
 * to this device's own key, so the stored session is useless without the keys (which KeyVault keeps).
 */
public final class AccountClient {
    static final int SESSION = 1;
    public static final int POLL_WAIT = 20;
    private static final int TIMEOUT_MS = 30_000;

    /** Where the session is kept between runs. */
    public interface Store {
        JSONObject load();

        void save(JSONObject session);
    }

    /** One HTTP call to the server: [status, body]. Replaceable in tests. */
    public interface Transport {
        Answer call(String method, String url, Map<String, String> headers, byte[] body, int timeoutMs) throws IOException;
    }

    /** One streaming HTTP call (an event stream): the status and headers, then the body as it arrives. */
    public interface StreamTransport {
        Stream open(String method, String url, Map<String, String> headers, byte[] body, int readTimeoutMs) throws IOException;
    }

    /** An answer whose body is read as it comes. close() ends the call. */
    public static final class Stream implements Closeable {
        public final int status;
        public final Map<String, String> headers;
        public final InputStream body;
        private final Runnable onClose;

        public Stream(int status, Map<String, String> headers, InputStream body, Runnable onClose) {
            this.status = status;
            this.headers = headers;
            this.body = body;
            this.onClose = onClose;
        }

        @Override
        public void close() {
            try {
                body.close();
            } catch (IOException ignored) {
                // closing anyway
            }
            if (onClose != null) onClose.run();
        }
    }

    public static final class Answer {
        public final int status;
        public final byte[] body;

        public Answer(int status, byte[] body) {
            this.status = status;
            this.body = body;
        }
    }

    /** A PC of the account, from the signed device log, and whether it's connected to the server now. */
    public static final class Computer {
        public final String id;
        public final boolean online;

        Computer(String id, boolean online) {
            this.id = id;
            this.online = online;
        }
    }

    public final String url;
    public final AccountCrypto.DeviceKeys keys;
    public final String kind;
    public final String name;
    private final Store store;
    private final Transport transport;
    private StreamTransport streams = AccountClient::httpStream;
    private final Envelope.Seen seen = new Envelope.Seen();

    private String account = "";
    private String state = "";
    private JSONObject tokens = new JSONObject();
    private AccountCrypto.PublicKeys server;
    private long pinSeq = -1;
    private String pinHead;
    private DeviceLog.State log;

    public AccountClient(String url, AccountCrypto.DeviceKeys keys, String kind, String name, Store store,
                         Transport transport) throws AccountError {
        this.url = AccountCrypto.checkUrl(url);
        this.keys = keys;
        this.kind = kind;
        this.name = name;
        this.store = store;
        this.transport = transport == null ? AccountClient::http : transport;
        load();
    }

    public synchronized String account() { return account; }

    /** "pending" until another device approves this one, then "approved". Empty when not signed in. */
    public synchronized String state() { return state; }

    public synchronized boolean signedIn() { return !tokens.optString("access").isEmpty(); }

    synchronized String accessToken() { return tokens.optString("access"); }

    static long now() { return System.currentTimeMillis() / 1000; }

    // --------------------------------------------------------------------------------------------- the session
    private byte[] aad() { return utf8(url + "\0" + keys.deviceId); }

    private synchronized void load() {
        JSONObject d = store.load();
        if (d == null || d.optInt("version") != SESSION || !url.equals(d.optString("url"))
                || !keys.deviceId.equals(d.optString("device"))) {
            return;
        }
        try {
            Object s = d.opt("server");
            server = s instanceof JSONObject ? AccountCrypto.PublicKeys.fromJson(s) : null;
            account = d.optString("account");
            state = d.optString("state");
            JSONObject pin = d.optJSONObject("log");
            if (pin != null && pin.opt("head") instanceof String) {
                pinSeq = pin.optLong("seq");
                pinHead = pin.optString("head");
            }
            String t = d.optString("tokens");
            if (!t.isEmpty()) {
                tokens = new JSONObject(new String(keys.open(unb64(t), "account-session", aad()), StandardCharsets.UTF_8));
            }
        } catch (AccountError | JSONException e) {
            tokens = new JSONObject();
        }
    }

    private synchronized void save() {
        JSONObject d = new JSONObject();
        try {
            d.put("version", SESSION);
            d.put("url", url);
            d.put("device", keys.deviceId);
            d.put("account", account);
            d.put("state", state);
            d.put("server", server == null ? JSONObject.NULL : server.toJson());
            if (pinHead != null) d.put("log", new JSONObject().put("seq", pinSeq).put("head", pinHead));
            d.put("tokens", tokens.length() == 0 ? ""
                    : b64(AccountCrypto.seal(keys.publicKeys, utf8(tokens.toString()), "account-session", aad())));
        } catch (JSONException | AccountError e) {
            throw new IllegalStateException(e);
        }
        store.save(d);
    }

    // -------------------------------------------------------------------------------------------- HTTP calls
    static Answer http(String method, String url, Map<String, String> headers, byte[] body, int timeoutMs)
            throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        try {
            c.setInstanceFollowRedirects(false);
            c.setConnectTimeout(15_000);
            c.setReadTimeout(timeoutMs);
            c.setUseCaches(false);
            c.setRequestMethod(method);
            for (Map.Entry<String, String> h : headers.entrySet()) c.setRequestProperty(h.getKey(), h.getValue());
            if (body.length > 0) {
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(body.length);
                try (OutputStream out = c.getOutputStream()) {
                    out.write(body);
                }
            }
            int status = c.getResponseCode();
            InputStream in = status >= 400 ? c.getErrorStream() : c.getInputStream();
            return new Answer(status, in == null ? new byte[0] : readAll(in, 8 * 1024 * 1024));
        } finally {
            c.disconnect();
        }
    }

    /** For tests: replace the streaming HTTP call. */
    public void useStreams(StreamTransport t) { streams = t; }

    /** The streaming call: no redirects (a redirect is an answer the caller sees as such), TLS as the platform checks it. */
    static Stream httpStream(String method, String url, Map<String, String> headers, byte[] body, int readTimeoutMs)
            throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        boolean opened = false;
        try {
            c.setInstanceFollowRedirects(false);
            c.setConnectTimeout(15_000);
            c.setReadTimeout(readTimeoutMs);
            c.setUseCaches(false);
            c.setRequestMethod(method);
            for (Map.Entry<String, String> h : headers.entrySet()) c.setRequestProperty(h.getKey(), h.getValue());
            if (body.length > 0) {
                c.setDoOutput(true);
                c.setFixedLengthStreamingMode(body.length);
                try (OutputStream out = c.getOutputStream()) {
                    out.write(body);
                }
            }
            int status = c.getResponseCode();
            InputStream in = status >= 400 ? c.getErrorStream() : c.getInputStream();
            Map<String, String> got = new HashMap<>();
            for (Map.Entry<String, List<String>> e : c.getHeaderFields().entrySet()) {
                if (e.getKey() != null && !e.getValue().isEmpty()) got.put(e.getKey(), e.getValue().get(0));
            }
            Stream s = new Stream(status, got, in == null ? new ByteArrayInputStream(new byte[0]) : in, c::disconnect);
            opened = true;
            return s;
        } finally {
            if (!opened) c.disconnect();
        }
    }

    /**
     * A signed, authorized request whose answer is streamed (the cloud chat's event stream, its JSON answers): the same
     * headers as every account call (sign_request over the method, the path with its query, the time, a nonce and the
     * body), a new access token and one more try after a 401. path is what goes after the server's address, e.g.
     * "/v1/app/api/v1/state?sid=...". Whatever the server answers comes back as it is, the caller reads status and body.
     */
    public Stream open(String method, String path, byte[] body, int readTimeoutMs) throws AccountError {
        byte[] data = body == null ? new byte[0] : body;
        for (int attempt = 1; ; attempt++) {
            Map<String, String> headers = AccountCrypto.signRequest(keys, method, path, data, now());
            String access;
            synchronized (this) {
                access = tokens.optString("access");
            }
            if (access.isEmpty()) throw new AccountError("This device isn't signed in.", 401);
            headers.put("Authorization", "Bearer " + access);
            headers.put("Accept-Encoding", "identity");  // an event stream must not wait in a compressor
            if (data.length > 0) headers.put("Content-Type", "application/json");
            Stream s;
            try {
                s = streams.open(method, url + path, headers, data, readTimeoutMs);
            } catch (IOException e) {
                throw new AccountError("Can't reach the account server.");
            }
            if (s.status == 401 && attempt == 1 && refresh(access)) {
                s.close();
                continue;
            }
            return s;
        }
    }

    static byte[] readAll(InputStream in, int limit) throws IOException {
        try (InputStream i = in) {
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            byte[] buf = new byte[16384];
            int n;
            while ((n = i.read(buf)) > 0) {
                if (out.size() + n > limit) throw new IOException("answer too large");
                out.write(buf, 0, n);
            }
            return out.toByteArray();
        }
    }

    private JSONObject call(String method, String path, Map<String, String> headers, byte[] body, int timeoutMs,
                            int[] status) throws AccountError {
        headers.put("Content-Type", "application/json");
        Answer a;
        try {
            a = transport.call(method, url + path, headers, body, timeoutMs);
        } catch (IOException e) {
            throw new AccountError("Can't reach the account server.");
        }
        status[0] = a.status;
        try {
            return new JSONObject(new String(a.body, StandardCharsets.UTF_8));
        } catch (JSONException e) {
            return new JSONObject();
        }
    }

    JSONObject request(String method, String path, JSONObject data, boolean auth, boolean sign, int timeoutMs)
            throws AccountError {
        byte[] body = data == null ? new byte[0] : utf8(data.toString());
        // A 401 on the first try refreshes the access token once and tries again.
        for (int attempt = 1; ; attempt++) {
            Map<String, String> headers = sign ? AccountCrypto.signRequest(keys, method, path, body, now())
                    : new java.util.HashMap<>();
            String access = "";
            if (auth) {
                synchronized (this) {
                    access = tokens.optString("access");
                }
                if (access.isEmpty()) throw new AccountError("This device isn't signed in.", 401);
                headers.put("Authorization", "Bearer " + access);
            }
            int[] status = {0};
            JSONObject answer = call(method, path, headers, body, timeoutMs, status);
            if (status[0] == 401 && auth && attempt == 1 && refresh(access)) continue;
            if (status[0] != 200) {
                String error = answer.opt("error") instanceof String ? answer.optString("error") : "";
                throw new AccountError(error.isEmpty() ? "The account server answered " + status[0] + "." : error, status[0]);
            }
            return answer;
        }
    }

    JSONObject request(String method, String path, JSONObject data) throws AccountError {
        return request(method, path, data, true, true, TIMEOUT_MS);
    }

    /** New tokens. A refresh token works once, so two threads never both use it: the second finds the access token
     * already changed and just tries again (client._refresh). */
    synchronized boolean refresh(String stale) throws AccountError {
        String access = tokens.optString("access");
        if (!stale.isEmpty() && !access.isEmpty() && !access.equals(stale)) return true;
        String token = tokens.optString("refresh");
        if (token.isEmpty()) return false;
        byte[] proof = keys.sign("token-refresh", AccountCrypto.sha256(utf8(token)));
        JSONObject body = new JSONObject();
        try {
            body.put("refresh", token).put("device", keys.deviceId).put("proof", b64(proof));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        int[] status = {0};
        JSONObject answer = call("POST", "/v1/refresh", new java.util.HashMap<>(), utf8(body.toString()), TIMEOUT_MS, status);
        JSONObject fresh = answer.optJSONObject("tokens");
        tokens = status[0] == 200 && fresh != null ? fresh : new JSONObject();
        save();
        return !tokens.optString("access").isEmpty();
    }

    // ------------------------------------------------------------------------------------------------ the server
    /** The server's keys, pinned the first time (client.server_keys). */
    public AccountCrypto.PublicKeys serverKeys() throws AccountError {
        JSONObject answer = request("GET", "/v1/server", null, false, false, TIMEOUT_MS);
        AccountCrypto.PublicKeys got;
        try {
            got = AccountCrypto.PublicKeys.fromJson(answer.opt("keys"));
        } catch (AccountError e) {
            throw new AccountError("The account server sent no usable keys.");
        }
        synchronized (this) {
            if (server == null) {
                server = got;
                save();
            } else if (!server.same(got)) {
                throw new AccountError("The account server's keys changed since this device first met it. "
                        + "Don't sign in until you know why.");
            }
        }
        return got;
    }

    /** Sign in; "pending" until another device of the account approves this one (approvalCode). */
    public String signIn(String accountName, String password, String totpCode) throws AccountError {
        serverKeys();
        JSONObject data = new JSONObject();
        try {
            data.put("name", accountName).put("password", password).put("totp_code", totpCode)
                    .put("device", keys.publicKeys.toJson()).put("device_name", name).put("kind", kind);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        JSONObject answer = request("POST", "/v1/signin", data, false, true, TIMEOUT_MS);
        JSONObject device = answer.optJSONObject("device");
        JSONObject fresh = answer.optJSONObject("tokens");
        if (device == null || fresh == null || !(answer.opt("account") instanceof String)) {
            throw new AccountError("The account server answered something unexpected.");
        }
        synchronized (this) {
            if (!answer.optString("account").equals(account)) {
                pinHead = null;
                pinSeq = -1;
            }
            account = answer.optString("account");
            state = device.optString("state");
            tokens = fresh;
            log = null;
            save();
            return state;
        }
    }

    public void signOut() {
        try {
            if (signedIn()) request("POST", "/v1/signout", new JSONObject());
        } catch (AccountError ignored) {
            // signed out here either way
        } finally {
            synchronized (this) {
                tokens = new JSONObject();
                state = "";
                log = null;
                save();
            }
        }
    }

    /** On a pending device: the code to type on the PC. Show fingerprint(keys.publicKeys) next to it. */
    public String approvalCode() throws AccountError {
        return request("POST", "/v1/devices/code", new JSONObject()).optString("code");
    }

    public String refreshState() throws AccountError {
        JSONArray devices = request("GET", "/v1/devices", null).optJSONArray("devices");
        JSONObject mine = null;
        for (int i = 0; devices != null && i < devices.length(); i++) {
            JSONObject d = devices.optJSONObject(i);
            if (d != null && keys.deviceId.equals(d.optString("id"))) mine = d;
        }
        if (mine == null) throw new AccountError("This device was removed from the account.", 403);
        synchronized (this) {
            if (!mine.optString("state").equals(state)) {
                state = mine.optString("state");
                save();
            }
            return state;
        }
    }

    /** The account's devices as its signed device log says, checked here (client.log_state). */
    public DeviceLog.State logState() throws AccountError {
        JSONArray records = request("GET", "/v1/log", null).optJSONArray("log");
        synchronized (this) {
            DeviceLog.State s = DeviceLog.replay(account, records, pinSeq, pinHead);
            if (pinHead == null || pinSeq != s.seq || !pinHead.equals(s.head)) {
                pinSeq = s.seq;
                pinHead = s.head;
                save();
            }
            log = s;
            return s;
        }
    }

    /** The names the account's devices were given, by device id. Only for showing: the names aren't signed, so
     *  which devices belong to the account always comes from the signed log (logState, computers). */
    public Map<String, String> deviceNames() throws AccountError {
        JSONArray devices = request("GET", "/v1/devices", null).optJSONArray("devices");
        Map<String, String> names = new HashMap<>();
        for (int i = 0; devices != null && i < devices.length(); i++) {
            JSONObject d = devices.optJSONObject(i);
            if (d != null && d.opt("name") instanceof String) names.put(d.optString("id"), d.optString("name"));
        }
        return names;
    }

    /** The account's PCs, from the signed log, with whether each is connected now. */
    public List<Computer> computers() throws AccountError {
        DeviceLog.State s = logState();
        JSONArray online = request("GET", "/v1/gateway/online", null).optJSONArray("online");
        Set<String> on = new TreeSet<>();
        for (int i = 0; online != null && i < online.length(); i++) on.add(online.optString(i));
        List<Computer> out = new ArrayList<>();
        for (Map.Entry<String, DeviceLog.Device> d : s.approved.entrySet()) {
            if (d.getValue().kind.equals("pc")) out.add(new Computer(d.getKey(), on.contains(d.getKey())));
        }
        return out;
    }

    private Envelope.Sender peer(String id) throws AccountError {
        DeviceLog.State s;
        synchronized (this) {
            s = log;
        }
        Envelope.Sender found = s == null ? null : s.lookup(id);
        return found != null ? found : logState().lookup(id);
    }

    public void send(String deviceId, String envelopeKind, byte[] payload) throws AccountError {
        Envelope.Sender to = peer(deviceId);
        if (to == null || to.kind.equals("server")) {
            throw new AccountError("That device isn't an approved device of this account.");
        }
        JSONObject env = Envelope.seal(keys, to.keys, account(), envelopeKind, payload, now());
        try {
            request("POST", "/v1/gateway/send", new JSONObject().put("envelope", env));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    /** Envelopes for this device, opened; refused[0] counts the ones that failed a check (client.receive).
     * Only one thread of the app may poll: the server hands each envelope out once (Tunnel does it). */
    public List<Envelope.Opened> receive(int wait, int[] refused) throws AccountError {
        JSONObject data;
        try {
            data = new JSONObject().put("wait", wait);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        JSONArray envelopes = request("POST", "/v1/gateway/poll", data, true, true, (wait + 30) * 1000)
                .optJSONArray("envelopes");
        List<Envelope.Opened> good = new ArrayList<>();
        for (int i = 0; envelopes != null && i < envelopes.length(); i++) {
            Object env = envelopes.opt(i);
            try {
                peer(Envelope.sender(env));
                DeviceLog.State s;
                synchronized (this) {
                    s = log;
                }
                good.add(Envelope.open(env, keys, account(), s::lookup, seen, now()));
            } catch (AccountError e) {
                if (e.status != 0) throw e;
                refused[0]++;
            }
        }
        return good;
    }
}
