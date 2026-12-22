package com.hayatexe.alice.account;

import static com.hayatexe.alice.account.AccountCrypto.ascii;
import static com.hayatexe.alice.account.AccountCrypto.canonical;
import static com.hayatexe.alice.account.AccountCrypto.concat;
import static com.hayatexe.alice.account.AccountCrypto.hex;
import static com.hayatexe.alice.account.AccountCrypto.sha256;
import static com.hayatexe.alice.account.AccountCrypto.unb64;

import java.util.Arrays;
import java.util.HashSet;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The account's signed, hash-chained list of devices (alice/account/devicelog.py), replayed and checked on the
 * phone, so the server can't add a device to the account, hide a removal, or show two devices different lists. */
public final class DeviceLog {
    static final String CONTEXT = "device-log";
    static final String RECOVERY = "recovery";
    private static final List<String> ACTIONS = Arrays.asList("root", "add", "revoke", "recovery");
    private static final List<String> KINDS = Arrays.asList("phone", "desktop", "pc", "server");
    private static final int MAX_ENTRY = 4096;
    private static final Set<String> FIELDS = new TreeSet<>(Arrays.asList(
            "account", "action", "by", "device", "keys", "kind", "prev", "seq", "time", "v"));

    private DeviceLog() {}

    /** An approved device: its keys and kind. */
    public static final class Device {
        public final AccountCrypto.PublicKeys keys;
        public final String kind;

        Device(AccountCrypto.PublicKeys keys, String kind) {
            this.keys = keys;
            this.kind = kind;
        }
    }

    /** The account as the log says it is after its last entry (devicelog.State). */
    public static final class State {
        public final String account;
        public final Map<String, Device> approved;
        final Set<String> revoked;
        AccountCrypto.PublicKeys recovery;
        public final long seq;
        public final String head;
        public final String root;

        State(String account, Map<String, Device> approved, Set<String> revoked, AccountCrypto.PublicKeys recovery,
              long seq, String head, String root) {
            this.account = account;
            this.approved = approved;
            this.revoked = revoked;
            this.recovery = recovery;
            this.seq = seq;
            this.head = head;
            this.root = root;
        }

        public State(String account) { this(account, new LinkedHashMap<>(), new HashSet<>(), null, 0, "", ""); }

        /** What the user compares between two devices: the first 20 hex digits of the root, in fours. */
        public String fingerprint() {
            String text = root.substring(0, Math.min(20, root.length())).toUpperCase(Locale.ROOT);
            StringBuilder out = new StringBuilder();
            for (int i = 0; i < text.length(); i += 4) {
                if (i > 0) out.append(' ');
                out.append(text, i, Math.min(i + 4, text.length()));
            }
            return out.toString();
        }

        public Envelope.Sender lookup(String id) {
            Device d = approved.get(id);
            return d == null ? null : new Envelope.Sender(d.keys, d.kind, "approved");
        }
    }

    private static boolean whole(Object x) { return x instanceof Integer || x instanceof Long; }

    private static JSONObject parse(State state, Object r) throws AccountError {
        if (!(r instanceof JSONObject)) throw new AccountError("Bad device log entry.");
        JSONObject record = (JSONObject) r;
        if (record.length() != 2 || !(record.opt("e") instanceof String) || !(record.opt("s") instanceof String)) {
            throw new AccountError("Bad device log entry.");
        }
        String e = record.optString("e");
        if (e.length() > MAX_ENTRY) throw new AccountError("Device log entry too long.");
        JSONObject entry;
        try {
            entry = new JSONObject(e);
        } catch (JSONException x) {
            throw new AccountError("Bad device log entry.");
        }
        Set<String> keys = new TreeSet<>();
        for (Iterator<String> it = entry.keys(); it.hasNext(); ) keys.add(it.next());
        if (!keys.equals(FIELDS) || !canonical(entry).equals(e)) throw new AccountError("Bad device log entry.");
        if (!whole(entry.opt("v")) || entry.optLong("v") != AccountCrypto.VERSION
                || !state.account.equals(entry.opt("account")) || !whole(entry.opt("seq"))
                || entry.optLong("seq") != state.seq || !state.head.equals(entry.opt("prev"))
                || !ACTIONS.contains(entry.opt("action"))) {
            throw new AccountError("The device log entry doesn't follow the log.");
        }
        if (!(entry.opt("device") instanceof String) || !(entry.opt("kind") instanceof String)
                || !(entry.opt("by") instanceof String) || !whole(entry.opt("time"))) {
            throw new AccountError("Bad device log entry.");
        }
        return entry;
    }

    private static AccountCrypto.PublicKeys keys(JSONObject entry) throws AccountError {
        Object k = entry.opt("keys");
        if (!(k instanceof JSONObject) || ((JSONObject) k).length() != 2) {
            throw new AccountError("Bad keys in the device log.");
        }
        try {
            return AccountCrypto.PublicKeys.fromJson(k);
        } catch (AccountError x) {
            throw new AccountError("Bad keys in the device log.");
        }
    }

    /** The state after record, or AccountError when it isn't a valid next entry (devicelog.check). */
    public static State check(State state, Object record) throws AccountError {
        JSONObject entry = parse(state, record);
        String action = entry.optString("action"), device = entry.optString("device"), by = entry.optString("by");
        String kind = entry.optString("kind");
        boolean isRoot = action.equals("root");
        if (isRoot != (state.seq == 0)) throw new AccountError("Only the first entry is the root.");
        AccountCrypto.PublicKeys keys = action.equals("revoke") ? null : keys(entry);
        if (action.equals("revoke") && (entry.opt("keys") != JSONObject.NULL || !kind.isEmpty())) {
            throw new AccountError("Bad device log entry.");
        }
        if (isRoot || action.equals("add")) {
            if (!device.equals(keys.deviceId()) || !KINDS.contains(kind)) {
                throw new AccountError("Bad device in the device log.");
            }
            if (state.approved.containsKey(device) || state.revoked.contains(device)) {
                throw new AccountError("That device is already in the log.");
            }
        }
        if (action.equals("recovery") && (!device.isEmpty() || !kind.isEmpty())) {
            throw new AccountError("Bad device log entry.");
        }
        if (action.equals("revoke") && !state.approved.containsKey(device)) {
            throw new AccountError("Only an approved device can be removed.");
        }

        AccountCrypto.PublicKeys signer;
        if (isRoot) {
            if (!by.equals(device)) throw new AccountError("The root signs itself.");
            signer = keys;
        } else if (by.equals(RECOVERY)) {
            if (!action.equals("add") || state.recovery == null) {
                throw new AccountError("The recovery key can only add a device.");
            }
            signer = state.recovery;
        } else if (state.approved.containsKey(by)) {
            signer = state.approved.get(by).keys;
        } else {
            throw new AccountError("The device log entry isn't signed by an approved device.");
        }
        JSONObject r = (JSONObject) record;
        try {
            AccountCrypto.verify(signer, CONTEXT, AccountCrypto.utf8(r.optString("e")), unb64(r.optString("s")));
        } catch (AccountError x) {
            throw new AccountError("A device log signature is wrong.");
        }

        Map<String, Device> approved = new LinkedHashMap<>(state.approved);
        Set<String> revoked = new HashSet<>(state.revoked);
        AccountCrypto.PublicKeys recovery = state.recovery;
        String head = hex(sha256(concat(ascii("ALICE-device-log-v1\0"), AccountCrypto.utf8(r.optString("e")),
                ascii("\0"), AccountCrypto.utf8(r.optString("s")))));
        if (isRoot || action.equals("add")) {
            approved.put(device, new Device(keys, kind));
        } else if (action.equals("revoke")) {
            approved.remove(device);
            revoked.add(device);
        } else {
            recovery = keys;
        }
        return new State(state.account, approved, revoked, recovery, state.seq + 1, head, isRoot ? head : state.root);
    }

    /** The next entry after state, signed by signer (whose id, or RECOVERY, is by) and checked as the server and every
     *  other device will (devicelog.make). keys: null for a removal. */
    static JSONObject make(State state, AccountCrypto.DeviceKeys signer, String by, String action, String device,
                           AccountCrypto.PublicKeys keys, String kind, long now) throws AccountError {
        Map<String, Object> entry = new LinkedHashMap<>();
        entry.put("v", AccountCrypto.VERSION);
        entry.put("account", state.account);
        entry.put("seq", state.seq);
        entry.put("prev", state.head);
        entry.put("action", action);
        entry.put("device", device);
        entry.put("keys", keys == null ? null : keys.toJson());
        entry.put("kind", kind);
        entry.put("by", by);
        entry.put("time", now);
        String text = canonical(entry);
        JSONObject record = new JSONObject();
        try {
            record.put("e", text).put("s", AccountCrypto.b64(signer.sign(CONTEXT, AccountCrypto.utf8(text))));
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
        check(state, record);
        return record;
    }

    /** A new account's first entry (devicelog.root). */
    static JSONObject root(String account, AccountCrypto.DeviceKeys keys, String kind, long now) throws AccountError {
        return make(new State(account), keys, keys.deviceId, "root", keys.deviceId, keys.publicKeys, kind, now);
    }

    /** Check a whole log (devicelog.replay). pinned: [seq, head] from this device's last check, or null. */
    public static State replay(String account, JSONArray records, long pinnedSeq, String pinnedHead) throws AccountError {
        if (records == null || records.length() == 0) throw new AccountError("The account has no device log.");
        State state = new State(account);
        boolean pinned = pinnedHead != null;
        for (int i = 0; i < records.length(); i++) {
            state = check(state, records.opt(i));
            if (pinned && state.seq == pinnedSeq && !state.head.equals(pinnedHead)) {
                throw new AccountError("The device log changed since this device last read it. Don't trust this server.");
            }
        }
        if (pinned && state.seq < pinnedSeq) {
            throw new AccountError("The device log is shorter than this device last saw. Don't trust this server.");
        }
        return state;
    }
}
