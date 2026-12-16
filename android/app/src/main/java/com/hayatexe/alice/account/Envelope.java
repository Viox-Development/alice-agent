package com.hayatexe.alice.account;

import static com.hayatexe.alice.account.AccountCrypto.b64;
import static com.hayatexe.alice.account.AccountCrypto.canonical;
import static com.hayatexe.alice.account.AccountCrypto.concat;
import static com.hayatexe.alice.account.AccountCrypto.random;
import static com.hayatexe.alice.account.AccountCrypto.u32;
import static com.hayatexe.alice.account.AccountCrypto.unb64;

import java.nio.ByteBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.json.JSONException;
import org.json.JSONObject;

/** Signed, end-to-end encrypted messages between the account's devices (alice/account/envelope.py): the server
 * passes them on and can read none of them, change none and replay none. */
public final class Envelope {
    static final String CONTEXT = "device-message";
    public static final List<String> KINDS = Arrays.asList("message", "stop", "answer", "event", "reply");
    public static final long WINDOW = 300;
    static final int MAX_BODY = 4 * 1024 * 1024;
    private static final String[] FIELDS = {"account", "from", "id", "kind", "time", "to", "v"};

    private Envelope() {}

    /** One device of the account as the device log says: its keys, its kind, and whether it's approved. */
    public static final class Sender {
        public final AccountCrypto.PublicKeys keys;
        public final String kind;
        public final String state;

        public Sender(AccountCrypto.PublicKeys keys, String kind, String state) {
            this.keys = keys;
            this.kind = kind;
            this.state = state;
        }
    }

    public interface Lookup { Sender find(String deviceId); }

    /** An opened envelope. */
    public static final class Opened {
        public final String sender;
        public final String kind;
        public final byte[] payload;
        public final long sent;

        Opened(String sender, String kind, byte[] payload, long sent) {
            this.sender = sender;
            this.kind = kind;
            this.payload = payload;
            this.sent = sent;
        }
    }

    static byte[] signedPart(byte[] header, byte[] sealed) { return concat(u32(header.length), header, sealed); }

    /** An envelope from this device to another of the account (envelope.seal). */
    public static JSONObject seal(AccountCrypto.DeviceKeys sender, AccountCrypto.PublicKeys recipient, String account,
                                  String kind, byte[] payload, long now) throws AccountError {
        if (!KINDS.contains(kind)) throw new AccountError("unknown kind");
        if (payload.length > MAX_BODY) throw new AccountError("too large");
        Map<String, Object> h = new LinkedHashMap<>();
        h.put("v", AccountCrypto.VERSION);
        h.put("id", b64(random(16)));
        h.put("account", account);
        h.put("from", sender.deviceId);
        h.put("to", recipient.deviceId());
        h.put("kind", kind);
        h.put("time", now);
        byte[] header = AccountCrypto.ascii(canonical(h));
        byte[] sealed = AccountCrypto.seal(recipient, payload, CONTEXT, header);
        byte[] signature = sender.sign(CONTEXT, signedPart(header, sealed));
        JSONObject env = new JSONObject();
        try {
            env.put("v", AccountCrypto.VERSION);
            env.put("h", b64(header));
            env.put("c", b64(sealed));
            env.put("s", b64(signature));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        return env;
    }

    static final class Parsed {
        JSONObject header;
        byte[] raw;
        byte[] sealed;
        byte[] signature;
    }

    private static String text(JSONObject o, String key) throws AccountError {
        Object x = o.opt(key);
        if (!(x instanceof String)) throw new AccountError("damaged envelope");
        return (String) x;
    }

    static Parsed parse(Object e) throws AccountError {
        if (!(e instanceof JSONObject)) throw new AccountError("not an envelope of this version");
        JSONObject env = (JSONObject) e;
        Object v = env.opt("v");
        if (!(v instanceof Integer) || (Integer) v != AccountCrypto.VERSION) {
            throw new AccountError("not an envelope of this version");
        }
        Parsed p = new Parsed();
        try {
            p.raw = unb64(text(env, "h"));
            p.sealed = unb64(text(env, "c"));
            p.signature = unb64(text(env, "s"));
            String text = StandardCharsets.US_ASCII.newDecoder().onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT).decode(ByteBuffer.wrap(p.raw)).toString();
            p.header = new JSONObject(text);
        } catch (AccountError | CharacterCodingException | JSONException x) {
            throw new AccountError("damaged envelope");
        }
        if (p.sealed.length > MAX_BODY + 1024) throw new AccountError("too large");
        int n = 0;
        for (Iterator<String> it = p.header.keys(); it.hasNext(); it.next()) n++;
        if (n != FIELDS.length) throw new AccountError("damaged envelope");
        for (String k : FIELDS) {
            Object x = p.header.opt(k);
            boolean number = k.equals("v") || k.equals("time");
            if (number ? !(x instanceof Integer || x instanceof Long) : !(x instanceof String)) {
                throw new AccountError("damaged envelope");
            }
        }
        if (p.header.optLong("v") != AccountCrypto.VERSION
                || !AccountCrypto.equal(p.raw, AccountCrypto.ascii(canonical(p.header)))) {
            throw new AccountError("damaged envelope");
        }
        return p;
    }

    /** The sending device's id, before any check: only to know whose keys to look up. */
    public static String sender(Object env) throws AccountError { return parse(env).header.optString("from"); }

    /** Ids already opened, kept while they could still pass the time check (envelope.Seen). */
    public static final class Seen {
        private final long window;
        private final Map<String, Long> ids = new HashMap<>();

        public Seen() { this(WINDOW); }

        public Seen(long window) { this.window = window; }

        public synchronized boolean add(String id, long sent, long now) {
            ids.values().removeIf(t -> t < now - 2 * window);
            if (ids.containsKey(id)) return false;
            ids.put(id, Math.max(sent, now));
            return true;
        }
    }

    /** Check an envelope meant for this device and open it (envelope.open_). */
    public static Opened open(Object env, AccountCrypto.DeviceKeys me, String account, Lookup lookup, Seen seen,
                              long now) throws AccountError {
        Parsed p = parse(env);
        JSONObject h = p.header;
        if (!h.optString("account").equals(account) || !h.optString("to").equals(me.deviceId)) {
            throw new AccountError("not for this device");
        }
        String kind = h.optString("kind");
        if (!KINDS.contains(kind)) throw new AccountError("unknown kind");
        String from = h.optString("from");
        Sender sender = lookup.find(from);
        if (sender == null || !"approved".equals(sender.state) || "server".equals(sender.kind)
                || !sender.keys.deviceId().equals(from)) {
            throw new AccountError("not from an approved device of this account");
        }
        AccountCrypto.verify(sender.keys, CONTEXT, signedPart(p.raw, p.sealed), p.signature);
        long time = h.optLong("time");
        if (Math.abs(now - time) > WINDOW) throw new AccountError("too old or from the future (check the clock)");
        byte[] payload = me.open(p.sealed, CONTEXT, p.raw);
        if (!seen.add(h.optString("id"), time, now)) throw new AccountError("already received");
        return new Opened(from, kind, payload, time);
    }
}
