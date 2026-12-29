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
import java.net.URI;
import java.net.URISyntaxException;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * This phone's sign-in to the ALICE account server: the phone's side of alice/account/client.py, for what the phone
 * does: sign in through the server's page in the browser (or with a computer's QR code), set up a new account with its
 * recovery code, let another device in or be let in, check the signed device list, and send and receive envelopes
 * through the gateway. Safe to use from several threads.
 *
 * The session (tokens, the server's pinned keys, the pinned device log) is kept through Store; the tokens are sealed
 * to this device's own key, so the stored session is useless without the keys (which KeyVault keeps).
 */
public final class AccountClient {
    /** The account server every ALICE uses unless its owner names another one, and what its address was before: the same as
     *  alice.account.client.DEFAULT_SERVER and FORMER_SERVERS (tests/test_account_panel.py keeps them together). */
    public static final String DEFAULT_SERVER = "https://alicelabs.app/account";
    public static final String[] FORMER_SERVERS = {"https://account.alicelabs.app", "https://204-216-213-242.sslip.io"};

    /** An address without its path: "https://alicelabs.app" (client.origin). "" when url is no address. */
    static String origin(String url) {
        try {
            URI u = new URI(url);
            if (u.getScheme() == null || u.getRawAuthority() == null) return "";
            String scheme = u.getScheme().toLowerCase(Locale.ROOT), host = u.getRawAuthority().toLowerCase(Locale.ROOT);
            return scheme + "://" + (scheme.equals("https") ? host.replaceAll(":443$", "") : host);
        } catch (URISyntaxException e) {
            return "";
        }
    }

    /** The address a server has now: DEFAULT_SERVER for one of its former addresses and for anything else at its own name
     *  (one name has one account server), any other as it is. */
    public static String today(String url) {
        String at = origin(url);
        if (at.equals(origin(DEFAULT_SERVER))) return DEFAULT_SERVER;
        for (String was : FORMER_SERVERS) if (at.equals(origin(was))) return DEFAULT_SERVER;
        return url;
    }

    /** The server a person named by hand; "alice.example.com" alone is https (client.typed). */
    public static String typed(String text) throws AccountError {
        String t = text == null ? "" : text.trim();
        if (t.matches("[\\w-]+(\\.[\\w-]+)+(:\\d+)?(/\\S*)?")) t = "https://" + t;
        return today(AccountCrypto.checkUrl(t));
    }

    static final int SESSION = 1;
    public static final int POLL_WAIT = 20;
    private static final int TIMEOUT_MS = 30_000;
    /** How the server says that this device's keys are spent: a removed device never comes back with them (store.py). */
    private static final String OLD_KEYS = "This device's keys can't be used for this account.";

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

        boolean html() {
            for (Map.Entry<String, String> h : headers.entrySet()) {
                if (h.getKey().equalsIgnoreCase("Content-Type")) return h.getValue().toLowerCase(Locale.ROOT).startsWith("text/html");
            }
            return false;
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
    private static final long JOIN_CODE_TTL = 280;  // seconds; the server's is 300 (store.APPROVAL_TTL)
    private final Object codes = new Object();  // one approval code is asked for at a time: each new one ends the last
    private String joinCode = "";
    private long joinCodeEnds;
    /** {vault: [generation, SHA-256 of its key]} as this phone opened them; null for a session from before the vault keys
     *  were signed, whose keys are taken as they are once (client._vault_pins). */
    private JSONObject vaultPins = new JSONObject();
    private String given = "";  // which keys, for which devices, this phone has signed over already (giveAgain)

    public AccountClient(String url, AccountCrypto.DeviceKeys keys, String kind, String name, Store store,
                         Transport transport) throws AccountError {
        this.url = today(AccountCrypto.checkUrl(url));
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
    private byte[] aad(String server) { return utf8(server + "\0" + keys.deviceId); }

    private synchronized void load() {
        JSONObject d = store.load();
        if (d == null || d.optInt("version") != SESSION || !url.equals(today(d.optString("url")))) return;
        String saved = d.optString("url");
        // Signed in with other keys (the phone made new ones after it was removed): only what it knows of the server stays.
        boolean mine = keys.deviceId.equals(d.optString("device"));
        try {
            Object s = d.opt("server");
            server = s instanceof JSONObject ? AccountCrypto.PublicKeys.fromJson(s) : null;
            account = d.optString("account");
            state = mine ? d.optString("state") : "";
            JSONObject pin = d.optJSONObject("log");
            if (pin != null && pin.opt("head") instanceof String) {
                pinSeq = pin.optLong("seq");
                pinHead = pin.optString("head");
            }
            vaultPins = d.optJSONObject("vaults");
            if (vaultPins == null && !(state.equals("approved") && !account.isEmpty())) vaultPins = new JSONObject();
            if (vaultPins == null && !mine) vaultPins = new JSONObject();
            given = mine ? d.optString("given") : "";
            String t = d.optString("tokens");
            if (mine && !t.isEmpty()) {
                tokens = new JSONObject(new String(keys.open(unb64(t), "account-session", aad(saved)), StandardCharsets.UTF_8));
            }
        } catch (AccountError | JSONException e) {
            tokens = new JSONObject();
            return;
        }
        if (mine && !saved.equals(url)) save();  // the server moved: kept under its new address, with the keys it had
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
            if (vaultPins != null) d.put("vaults", vaultPins);
            if (!given.isEmpty()) d.put("given", given);
            d.put("tokens", tokens.length() == 0 ? ""
                    : b64(AccountCrypto.seal(keys.publicKeys, utf8(tokens.toString()), "account-session", aad(url))));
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
            if (access.isEmpty()) throw new AccountError("This device isn't signed in.", 401, "signed_out");
            headers.put("Authorization", "Bearer " + access);
            headers.put("Accept-Encoding", "identity");  // an event stream must not wait in a compressor
            if (data.length > 0) headers.put("Content-Type", "application/json");
            Stream s;
            try {
                s = streams.open(method, url + path, headers, data, readTimeoutMs);
            } catch (IOException e) {
                throw new AccountError("Can't reach the account server.", 0, "unreachable");
            }
            if (s.status == 401 && attempt == 1 && refresh(access)) {
                s.close();
                continue;
            }
            if (s.status >= 400 && s.html()) {  // a web page: something else answered at the account server's address
                s.close();
                throw new AccountError("Can't reach the account server.", 0, "unreachable");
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
            throw new AccountError("Can't reach the account server.", 0, "unreachable");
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
                if (access.isEmpty()) throw new AccountError("This device isn't signed in.", 401, "signed_out");
                headers.put("Authorization", "Bearer " + access);
            }
            int[] status = {0};
            JSONObject answer = call(method, path, headers, body, timeoutMs, status);
            if (status[0] == 401 && auth && attempt == 1 && refresh(access)) continue;
            if (status[0] != 200) {
                String error = answer.opt("error") instanceof String ? answer.optString("error") : "";
                if (error.isEmpty() && status[0] != 401) {  // the account server always says why: something else answered for it
                    throw new AccountError("Can't reach the account server.", 0, "unreachable");
                }
                String code = answer.opt("code") instanceof String ? answer.optString("code") : status[0] == 401 && auth ? "signed_out" : "";
                if (code.isEmpty() && error.startsWith(OLD_KEYS)) code = "device_keys";
                throw new AccountError(error.isEmpty() ? "The account server answered " + status[0] + "." : error, status[0], code);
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
        boolean refused = (status[0] == 400 || status[0] == 401 || status[0] == 403) && !answer.optString("error").isEmpty();
        if (!refused && (status[0] != 200 || fresh == null)) {  // it is restarting or busy: signed in all the same
            throw new AccountError("Can't reach the account server.", 0, "unreachable");
        }
        tokens = refused ? new JSONObject() : fresh;
        save();
        return !tokens.optString("access").isEmpty();
    }

    // ------------------------------------------------------------------------------------------------ the server
    /** The server's keys, pinned the first time (client.server_keys). */
    public AccountCrypto.PublicKeys serverKeys() throws AccountError {
        return keysOf(request("GET", "/v1/server", null, false, false, TIMEOUT_MS));
    }

    /** What the server is and offers (release, link, signup...), its keys checked like serverKeys(). */
    public JSONObject serverInfo() throws AccountError {
        JSONObject answer = request("GET", "/v1/server", null, false, false, TIMEOUT_MS);
        keysOf(answer);
        return answer;
    }

    private AccountCrypto.PublicKeys keysOf(JSONObject answer) throws AccountError {
        AccountCrypto.PublicKeys got;
        try {
            got = AccountCrypto.PublicKeys.fromJson(answer.opt("keys"));
        } catch (AccountError e) {
            throw new AccountError("The account server sent no usable keys.");
        }
        synchronized (this) {
            if (server == null) {
                server = got;  // kept for good once a sign-in there is done (enter)
                if (!tokens.optString("access").isEmpty()) save();
            } else if (!server.same(got)) {
                throw new AccountError("The account server's keys changed since this device first met it. "
                        + "Don't sign in until you know why.", 0, "server_changed");
            }
        }
        return got;
    }

    /** Sign in; "pending" until another device of the account approves this one (approvalCode). */
    public String signIn(String accountName, String password, String totpCode) throws AccountError {
        serverKeys();
        return enter(request("POST", "/v1/signin", withDevice("name", accountName, "password", password, "totp_code", totpCode),
                false, true, TIMEOUT_MS));
    }

    /** A JSON object from name, value, name, value... */
    static JSONObject json(Object... pairs) {
        JSONObject o = new JSONObject();
        try {
            for (int i = 0; i < pairs.length; i += 2) o.put((String) pairs[i], pairs[i + 1]);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        return o;
    }

    private JSONObject withDevice(Object... pairs) {
        JSONObject o = json(pairs);
        try {
            return o.put("device", keys.publicKeys.toJson()).put("device_name", name).put("kind", kind);
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    /** The server let this phone in: keep its account, state and tokens. Returns the state. */
    private String enter(JSONObject answer) throws AccountError {
        JSONObject device = answer.optJSONObject("device");
        JSONObject fresh = answer.optJSONObject("tokens");
        if (device == null || fresh == null || !(answer.opt("account") instanceof String)) {
            throw new AccountError("The account server answered something unexpected.");
        }
        synchronized (this) {
            if (!answer.optString("account").equals(account)) {
                forgetPins();  // another account: its log and vault keys are checked afresh
            }
            account = answer.optString("account");
            state = device.optString("state");
            tokens = fresh;
            log = null;
            save();
            return state;
        }
    }

    private void forgetPins() {
        pinHead = null;
        pinSeq = -1;
        vaultPins = new JSONObject();
        given = "";
        log = null;
    }

    // ------------------------------------------------------------ signing in on the server's page in the browser
    /** A sign-in under way in the browser: the page to open, and when it runs out (seconds since 1970). */
    public static final class Link {
        public final String id;
        public final String url;
        public final long ends;

        Link(String id, String url, long ends) {
            this.id = id;
            this.url = url;
            this.ends = ends;
        }
    }

    /** Start one (client.begin_link). mode: "signin", "confirm" (prove once more who the user is) or "add" (another way to
     *  sign in). The page comes back to alice://linked?link=...&code=...; the code alone opens nothing: finishLink signs
     *  it with this phone's key, so another app that catches the address gets nowhere. */
    public Link beginLink(String mode) throws AccountError {
        serverKeys();
        JSONObject a;
        try {
            a = request("POST", "/v1/link/begin", withDevice("mode", mode, "back", "app"), !mode.equals("signin"), true, TIMEOUT_MS);
        } catch (AccountError e) {
            if (e.status == 404) throw new AccountError("This server is too old for signing in through the browser.", 404, "old");
            throw e;
        }
        String id = a.optString("link"), path = a.optString("path");
        if (!id.matches("[A-Za-z0-9_-]{8,64}") || !path.matches("(/[a-z]{1,40}){1,4}")) {
            throw new AccountError("The account server answered something unexpected.");
        }
        return new Link(id, origin(url) + path + "#" + id, a.optLong("ends"));  // path counts from the server's name, not from url
    }

    /** "waiting", "opened" or "done". */
    public String linkState(String link) throws AccountError {
        return request("POST", "/v1/link/state", withDevice("link", link), false, true, TIMEOUT_MS).optString("state");
    }

    /** The page came back with its code, or the user typed it. Returns what was added for mode "add", else "". */
    public String finishLink(String link, String code) throws AccountError {
        JSONObject a = request("POST", "/v1/link/finish", withDevice("link", link, "code", code), false, true, TIMEOUT_MS);
        if (a.opt("added") instanceof String) return a.optString("added");
        enter(a);
        return "";
    }

    // ------------------------------------------------------------------------ this phone's own passkeys, without the browser
    /** The server's question for the phone's Credential Manager (WebAuthn options as JSON): add asks for a new passkey of the
     *  account the phone is in, otherwise it signs in with one. In a browser the page's address keeps a passkey for the
     *  server it belongs to. Here only this check does: a server that hands on another one's question would get an answer
     *  that signs it in there. Code "passkey": not with a passkey here, the browser page is the way. */
    public String passkeyQuestion(boolean add) throws AccountError {
        if (!add) serverKeys();
        JSONObject asked = passkeyCall(add ? "register/begin" : "login/begin", add ? new JSONObject() : withDevice(), add)
                .optJSONObject("publicKey");
        JSONObject rp = asked == null || !add ? null : asked.optJSONObject("rp");
        String name = asked == null ? "" : add ? rp == null ? "" : rp.optString("id") : asked.optString("rpId");
        if (asked == null || asked.optString("challenge").isEmpty() || !name.equals(host(url))) {
            throw new AccountError("The account server's passkeys belong to another address.", 0, "passkey");
        }
        return asked.toString();
    }

    /** Sign in with what the Credential Manager answered. Like every other way it lets a new phone only wait, and for a
     *  phone that is in the account already it counts as proof of who holds it. Returns the state. */
    public String passkeySignIn(String answer) throws AccountError {
        return enter(passkeyCall("login/finish", withDevice("credential", credential(answer)), false));
    }

    /** The account gets the passkey that the Credential Manager made. */
    public void passkeyAdd(String answer) throws AccountError {
        passkeyCall("register/finish", json("credential", credential(answer)), true);
    }

    private static JSONObject credential(String answer) throws AccountError {
        try {
            return new JSONObject(answer);
        } catch (JSONException e) {
            throw new AccountError("The phone gave no usable passkey.", 0, "passkey");
        }
    }

    private JSONObject passkeyCall(String action, JSONObject data, boolean signedIn) throws AccountError {
        try {
            return request("POST", "/v1/passkeys/" + action, data, signedIn, true, TIMEOUT_MS);
        } catch (AccountError e) {
            // 404: the server has none. 403: they belong to another name of it. At a sign-in 400 and 401: it refuses this
            // one, or this phone's keys, and only its page says which.
            boolean page = e.status == 404 || e.status == 403 || (!signedIn && (e.status == 400 || e.status == 401));
            throw page && e.code.isEmpty() ? new AccountError(e.getMessage(), e.status, "passkey") : e;
        }
    }

    /** The name in an address, without its port. "" when url is no address. */
    static String host(String url) {
        String at = origin(url);
        return at.substring(at.indexOf("://") < 0 ? 0 : at.indexOf("://") + 3).replaceAll(":\\d+$", "");
    }

    // -------------------------------------------------------------------------------- a new account's first device
    /** Finish a new account on its first device: the device log and the vaults. Returns the recovery code, which the user
     *  must write down, or "" when the vaults are there already. Goes on where an earlier try stopped (client.set_up). */
    public String setUp() throws AccountError {
        if (!state().equals("approved") || vaults().length() > 0) return "";
        AccountCrypto.PublicKeys server = serverKeys();
        JSONArray records = request("GET", "/v1/log", null).optJSONArray("log");
        if (records == null || records.length() == 0) {
            request("POST", "/v1/log/start", json("record", DeviceLog.root(account(), keys, kind, now())));
        }
        byte[] recovery = AccountCrypto.random(32);
        JSONObject record = entry("recovery", "", AccountCrypto.recoverySigner(recovery).publicKeys, "");
        JSONObject wrapped = new JSONObject(), proofs = new JSONObject(), forRecovery = new JSONObject();
        List<Vault.Key> made = new ArrayList<>();
        try {
            for (String n : Vault.VAULTS) {
                Vault.Key k = Vault.newKey(n);
                made.add(k);
                JSONObject blobs = new JSONObject(), signed = new JSONObject();
                wrap(k, keys.deviceId, keys.publicKeys, kind, blobs, signed);
                wrap(k, Vault.SERVER, server, Vault.SERVER, blobs, signed);
                wrapped.put(n, blobs);
                proofs.put(n, signed);
                forRecovery.put(n, b64(Vault.recoveryWrap(k, account(), recovery)));
            }
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        request("POST", "/v1/vaults/create", json("keys", wrapped, "proofs", proofs, "recovery", forRecovery,
                "verifier", b64(Vault.recoveryVerifier(recovery)), "record", record));
        pin(made);
        return AccountCrypto.recoveryCode(recovery);
    }

    private JSONObject vaults() throws AccountError {
        JSONObject v = request("GET", "/v1/vaults", null).optJSONObject("vaults");
        return v == null ? new JSONObject() : v;
    }

    /** k wrapped for one holder, when it may have it, with this phone's signature over that ("vault-wrap"). */
    private void wrap(Vault.Key k, String holder, AccountCrypto.PublicKeys to, String toKind, JSONObject blobs, JSONObject signed)
            throws AccountError {
        if (!Vault.mayHold(k.vault, toKind)) return;
        byte[] blob = Vault.wrapFor(k, account(), to, toKind);
        try {
            blobs.put(holder, b64(blob));
            signed.put(holder, b64(keys.sign("vault-wrap", Vault.wrapMessage(account(), k.vault, k.generation, holder, blob))));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    private synchronized void pin(List<Vault.Key> held) {
        if (vaultPins == null) vaultPins = new JSONObject();
        try {
            for (Vault.Key k : held) vaultPins.put(k.vault, new JSONArray().put(k.generation).put(k.digest()));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        save();
    }

    /** The vault keys this phone holds, each once it is sure where it came from (client._checked_key): the same key as
     *  before for a generation this phone has seen, or a new one signed by an approved device of the signed log. */
    private List<Vault.Key> vaultKeys() throws AccountError {
        JSONObject vaults = vaults();
        JSONObject pins;
        synchronized (this) {
            pins = vaultPins;
        }
        List<Vault.Key> held = new ArrayList<>();
        for (String n : Vault.VAULTS) {
            JSONObject v = vaults.optJSONObject(n);
            if (v == null || !(v.opt("key") instanceof String)) continue;
            int generation = v.optInt("generation");
            byte[] wrapped = unb64(v.optString("key"));
            Vault.Key k = Vault.unwrap(keys, account(), n, generation, wrapped);
            JSONArray pinned = pins == null ? null : pins.optJSONArray(n);
            if (pinned != null && generation == pinned.optInt(0)) {
                if (!k.digest().equals(pinned.optString(1))) {
                    throw new AccountError("The server sent another key for a vault than before. Did somebody start the account over? Then remove "
                            + "this device on another one and sign in here again. If nobody did, don't trust this server.");
                }
            } else if (pinned != null && generation < pinned.optInt(0)) {
                throw new AccountError("The server went back to an old vault key. Don't trust this server.");
            } else if (pins != null) {
                DeviceLog.Device by = logState().approved.get(v.optString("by"));
                try {
                    if (by == null || !(v.opt("proof") instanceof String)) throw new AccountError("unsigned");
                    AccountCrypto.verify(by.keys, "vault-wrap",
                            Vault.wrapMessage(account(), n, generation, keys.deviceId, wrapped), unb64(v.optString("proof")));
                } catch (AccountError e) {
                    throw new AccountError("A vault key isn't signed by one of your devices. Update ALICE on your other devices, "
                            + "then try again.");
                }
            }
            held.add(k);
        }
        if (held.isEmpty()) {
            throw new AccountError("This device can't open the vaults yet; approve it from another device first.");
        }
        pin(held);
        return held;
    }

    private void giveKeys(String deviceId, AccountCrypto.PublicKeys to, String toKind, List<Vault.Key> held) throws AccountError {
        JSONObject wrapped = new JSONObject(), proofs = new JSONObject();
        for (Vault.Key k : held) {
            JSONObject blobs = new JSONObject(), signed = new JSONObject();
            wrap(k, deviceId, to, toKind, blobs, signed);
            if (blobs.length() == 0) continue;
            try {
                wrapped.put(k.vault, blobs.opt(deviceId));
                proofs.put(k.vault, signed.opt(deviceId));
            } catch (JSONException e) {
                throw new IllegalStateException(e);
            }
        }
        if (wrapped.length() > 0) {
            request("POST", "/v1/vaults/keys", json("device", deviceId, "keys", wrapped, "proofs", proofs));
        }
    }

    /**
     * Sign the vault keys over to every device of the account once more, once for each set of keys and devices. A device let
     * in by an ALICE from before the keys were signed, or through a server from then, holds unsigned ones and can't take
     * them; the server keeps the newest, so this heals it (client.give_again). Only for a server that keeps signatures.
     */
    public void giveAgain() throws AccountError {
        if (!state().equals("approved")) return;
        DeviceLog.State s = logState();
        List<Vault.Key> held = vaultKeys();
        StringBuilder all = new StringBuilder(s.head);
        for (Vault.Key k : held) all.append(' ').append(k.vault).append(k.generation);
        synchronized (this) {
            if (all.toString().equals(given)) return;
        }
        for (Map.Entry<String, DeviceLog.Device> d : s.approved.entrySet()) giveKeys(d.getKey(), d.getValue().keys, d.getValue().kind, held);
        synchronized (this) {
            given = all.toString();
            save();
        }
    }

    private JSONObject entry(String action, String device, AccountCrypto.PublicKeys of, String ofKind) throws AccountError {
        return DeviceLog.make(logState(), keys, keys.deviceId, action, device, of, ofKind, now());
    }

    // -------------------------------------------------------------------------------------------- letting devices in
    /** Another device waiting to be let in. The name is what that device calls itself. */
    public static final class Waiting {
        public final String id;
        public final String name;
        public final String kind;
        public final String fingerprint;
        final AccountCrypto.PublicKeys keys;

        Waiting(String id, String name, String kind, AccountCrypto.PublicKeys keys) {
            this.id = id;
            this.name = name;
            this.kind = kind;
            this.keys = keys;
            this.fingerprint = AccountCrypto.fingerprint(keys);
        }
    }

    /** The device that showed an alice://approve code, checked against that code: its keys as the server lists them must
     *  have the fingerprint on its screen, so the server can't slip other keys in. */
    public Waiting waiting(AliceLink code) throws AccountError {
        JSONArray devices = request("GET", "/v1/devices", null).optJSONArray("devices");
        for (int i = 0; devices != null && i < devices.length(); i++) {
            JSONObject d = devices.optJSONObject(i);
            if (d == null || !code.device.equals(d.optString("id")) || !"pending".equals(d.optString("state"))) continue;
            AccountCrypto.PublicKeys k = AccountCrypto.PublicKeys.fromJson(d.opt("keys"));
            if (!k.deviceId().equals(code.device) || !AccountCrypto.sameFingerprint(AccountCrypto.fingerprint(k), code.fingerprint)) {
                throw new AccountError("The fingerprint doesn't match the device's keys. Don't approve it.", 0, "fingerprint");
            }
            return new Waiting(code.device, d.optString("name"), d.optString("kind"), k);
        }
        throw new AccountError("That device isn't waiting for approval.", 0, "not_waiting");
    }

    /** Let it in: sign it into the device log, then give it the vault keys (client.approve). */
    public void approve(Waiting w, String approvalCode) throws AccountError {
        List<Vault.Key> held = vaultKeys();  // first: a device let in without keys could never be let in again
        JSONObject record = entry("add", w.id, w.keys, w.kind);
        request("POST", "/v1/devices/approve", json("device", w.id, "code", approvalCode, "record", record));
        giveKeys(w.id, w.keys, w.kind, held);
    }

    /** Sign in with the QR code an approved device shows (client.join). "pending" until its owner says yes there; the note
     *  that lets them only say yes is sealed with the key in the code, which the server never sees. The account must be the
     *  one the code names. */
    public String join(AliceLink code) throws AccountError {
        if (!code.server.equals(url)) throw new AccountError("That isn't a code from ALICE.", 0, "bad_code");
        serverKeys();
        synchronized (codes) {
            JSONObject a = request("POST", "/v1/devices/join", withDevice("invite", code.invite), false, true, TIMEOUT_MS);
            String now = enter(a);
            // The code names the account by the first entry of its device log, so the server can't lead the phone into another.
            try {
                if (!logState().root.equals(code.root)) throw new AccountError("");
            } catch (AccountError e) {
                signOut();
                synchronized (this) {
                    account = "";
                    forgetPins();
                    save();
                }
                if (e.status != 0 || "unreachable".equals(e.code)) throw e;  // not known: the code is shown once more
                throw new AccountError("The server led to another account than the code. Don't trust this server.", 0, "other_account");
            }
            joinCode = a.optString("code");
            joinCodeEnds = now() + JOIN_CODE_TTL;
            if (!joinCode.isEmpty()) {
                byte[] note = utf8(json("code", joinCode, "fingerprint", AccountCrypto.fingerprint(keys.publicKeys)).toString());
                byte[] sealed = AccountCrypto.encrypt(code.key, note, "device-join", utf8(keys.deviceId));
                request("POST", "/v1/devices/note", json("note", b64(sealed)));
            }
            return now;
        }
    }

    /** What this waiting phone shows: its approval code, its fingerprint, and both as a QR code's text. */
    public String approvalText(String approvalCode) {
        return AliceLink.approve(keys.deviceId, approvalCode, AccountCrypto.fingerprint(keys.publicKeys));
    }

    /** On a waiting phone with no other device to let it in: the recovery code does (client.recover). */
    public void recover(String recoveryCode) throws AccountError {
        byte[] recovery = AccountCrypto.parseRecoveryCode(recoveryCode);
        JSONObject record;
        DeviceLog.State s = logState();
        try {
            record = DeviceLog.make(s, AccountCrypto.recoverySigner(recovery), DeviceLog.RECOVERY, "add", keys.deviceId,
                    keys.publicKeys, kind, now());
        } catch (AccountError e) {
            throw new AccountError("The recovery code doesn't belong to this account.", 0, "recovery_other");
        }
        JSONObject vaults = request("POST", "/v1/recovery", json("verifier", b64(Vault.recoveryVerifier(recovery)),
                "record", record)).optJSONObject("vaults");
        List<Vault.Key> held = new ArrayList<>();
        for (String n : Vault.VAULTS) {
            JSONObject v = vaults == null ? null : vaults.optJSONObject(n);
            if (v == null) continue;
            held.add(Vault.recoveryUnwrap(recovery, account(), n, v.optInt("generation"), unb64(v.optString("recovery"))));
        }
        synchronized (this) {
            state = "approved";
            save();
        }
        pin(held);
        giveKeys(keys.deviceId, keys.publicKeys, kind, held);
    }

    /** Replace the recovery key; the old code stops working at once (client.new_recovery_code). */
    public String newRecoveryCode() throws AccountError {
        byte[] recovery = AccountCrypto.random(32);
        JSONObject wraps = new JSONObject();
        try {
            for (Vault.Key k : vaultKeys()) wraps.put(k.vault, b64(Vault.recoveryWrap(k, account(), recovery)));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        request("POST", "/v1/recovery/replace", json("recovery", wraps, "verifier", b64(Vault.recoveryVerifier(recovery)),
                "record", entry("recovery", "", AccountCrypto.recoverySigner(recovery).publicKeys, "")));
        return AccountCrypto.recoveryCode(recovery);
    }

    // --------------------------------------------------------------------------------------------- the account itself
    /** The account as its owner sees it: {state, vaults, reset, ways, usage, limited, fresh}; a waiting phone gets the first
     *  three. {old: true} from a server before all this, which has no ways to add, no starting over and no deleting. */
    public JSONObject accountInfo() throws AccountError {
        try {
            return request("GET", "/v1/account", null);
        } catch (AccountError e) {
            if (e.status == 404) return json("old", true);
            throw e;
        }
    }

    public void removeWay(String wayKind, String id) throws AccountError {
        request("POST", "/v1/account/ways/remove", json("kind", wayKind, "id", id));
    }

    /** Delete the account with everything it keeps on the server, for good. */
    public void deleteAccount() throws AccountError {
        request("POST", "/v1/account/delete", json("sure", true));
        synchronized (this) {
            tokens = new JSONObject();
            account = "";
            state = "";
            forgetPins();
            save();
        }
    }

    /** Every device and the recovery code are lost: ask to start over. When it may be done (seconds since 1970). */
    public long askReset() throws AccountError {
        return (long) request("POST", "/v1/account/reset", json("action", "ask")).optDouble("at");
    }

    public void stopReset() throws AccountError { request("POST", "/v1/account/reset", json("action", "stop")); }

    /** Empty the account, once the wait is over, and set it up again. Returns the new recovery code. */
    public String startOver() throws AccountError {
        request("POST", "/v1/account/reset", json("action", "start"));
        synchronized (this) {
            forgetPins();
            state = "approved";
            save();
        }
        return setUp();
    }

    /** Whether ALICE in the cloud has a model to answer with (cloud_chat.py state). */
    public boolean cloudReady() throws AccountError {
        try (Stream s = open("GET", "/v1/app/api/v1/state", null, TIMEOUT_MS)) {
            if (s.status != 200) throw new AccountError("The cloud answered " + s.status + ".", s.status);
            return new JSONObject(new String(readAll(s.body, 1024 * 1024), StandardCharsets.UTF_8)).optBoolean("model_ready");
        } catch (IOException e) {
            throw new AccountError("Can't reach the account server.", 0, "unreachable");
        } catch (JSONException e) {
            throw new AccountError("The account server answered something unexpected.");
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

    /** On a pending device: the code to type on the PC. Show fingerprint(keys.publicKeys) next to it. The code a join left
     *  for the device that invited this one is kept while it is good: asking for another would end it. */
    public String approvalCode() throws AccountError {
        synchronized (codes) {
            if (!joinCode.isEmpty() && now() < joinCodeEnds) return joinCode;
            return request("POST", "/v1/devices/code", new JSONObject()).optString("code");
        }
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
