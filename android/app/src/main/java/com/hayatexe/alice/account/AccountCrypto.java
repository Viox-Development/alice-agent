package com.hayatexe.alice.account;

import com.google.crypto.tink.subtle.Ed25519Sign;
import com.google.crypto.tink.subtle.Ed25519Verify;
import com.google.crypto.tink.subtle.Hkdf;
import com.google.crypto.tink.subtle.X25519;

import java.io.ByteArrayOutputStream;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collection;
import java.util.Iterator;
import java.util.List;
import java.util.Locale;
import java.util.Map;

import javax.crypto.Cipher;
import javax.crypto.spec.GCMParameterSpec;
import javax.crypto.spec.SecretKeySpec;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The cryptography of the ALICE account (#1054), byte for byte what alice/account/crypto.py and api.py do, so the
 * phone and a PC can check each other: Ed25519 signatures and X25519 + HKDF-SHA256 + AES-256-GCM sealed boxes, each
 * bound to a context. Ed25519 and X25519 come from Tink, because Android has them itself only from API 33.
 *
 * Every check that fails throws AccountError and never says which part was wrong.
 */
public final class AccountCrypto {
    public static final int VERSION = 1;
    static final int NONCE_SIZE = 12;
    static final byte[] PREFIX = ascii("ALICE-account-v1");
    private static final SecureRandom RANDOM = new SecureRandom();

    private AccountCrypto() {}

    // -------------------------------------------------------------------------------------------------- bytes
    static byte[] ascii(String s) { return s.getBytes(StandardCharsets.US_ASCII); }

    static byte[] utf8(String s) { return s.getBytes(StandardCharsets.UTF_8); }

    static byte[] concat(byte[]... parts) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (byte[] p : parts) out.write(p, 0, p.length);
        return out.toByteArray();
    }

    static byte[] u32(int n) { return new byte[]{(byte) (n >>> 24), (byte) (n >>> 16), (byte) (n >>> 8), (byte) n}; }

    /** Length-prefixed concatenation: no two different part lists give the same bytes (crypto._framed). */
    static byte[] framed(byte[]... parts) {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        for (byte[] p : parts) {
            out.write(u32(p.length), 0, 4);
            out.write(p, 0, p.length);
        }
        return out.toByteArray();
    }

    static byte[] random(int n) {
        byte[] b = new byte[n];
        RANDOM.nextBytes(b);
        return b;
    }

    /** URL-safe base64 without padding, as crypto.b64. */
    public static String b64(byte[] bytes) { return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes); }

    public static byte[] unb64(String text) throws AccountError {
        if (text == null || text.length() > 1_000_000 || !text.matches("[A-Za-z0-9_-]*") || text.length() % 4 == 1) {
            throw new AccountError("not base64");
        }
        try {
            return Base64.getUrlDecoder().decode(text);
        } catch (IllegalArgumentException e) {
            throw new AccountError("not base64");
        }
    }

    static String hex(byte[] bytes) {
        StringBuilder s = new StringBuilder(bytes.length * 2);
        for (byte b : bytes) s.append(String.format(Locale.ROOT, "%02x", b & 255));
        return s.toString();
    }

    static byte[] sha256(byte[] data) {
        try {
            return MessageDigest.getInstance("SHA-256").digest(data);
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException(e);
        }
    }

    static boolean equal(byte[] a, byte[] b) { return MessageDigest.isEqual(a, b); }

    static byte[] context(String name) throws AccountError {
        if (name == null || name.isEmpty() || name.length() > 64 || !name.matches("[\\x01-\\x7f]+")) {
            throw new AccountError("invalid context");
        }
        return ascii(name);
    }

    // ------------------------------------------------------------------------------------------ canonical JSON
    /**
     * json.dumps(x, sort_keys=True, separators=(",", ":"), ensure_ascii=True) for the values the account signs
     * (no floats): one text per value, so a signature covers exactly one meaning. Takes org.json values, Maps,
     * Lists, Strings, whole numbers, booleans and null.
     */
    public static String canonical(Object x) throws AccountError {
        StringBuilder out = new StringBuilder();
        write(out, x);
        return out.toString();
    }

    private static void write(StringBuilder out, Object x) throws AccountError {
        if (x == null || x == JSONObject.NULL) {
            out.append("null");
        } else if (x instanceof Boolean) {
            out.append(((Boolean) x) ? "true" : "false");
        } else if (x instanceof Integer || x instanceof Long || x instanceof Short || x instanceof Byte) {
            out.append(((Number) x).longValue());
        } else if (x instanceof String) {
            quote(out, (String) x);
        } else if (x instanceof JSONArray) {
            JSONArray a = (JSONArray) x;
            out.append('[');
            for (int i = 0; i < a.length(); i++) {
                if (i > 0) out.append(',');
                write(out, a.opt(i));
            }
            out.append(']');
        } else if (x instanceof Collection) {
            out.append('[');
            boolean first = true;
            for (Object v : (Collection<?>) x) {
                if (!first) out.append(',');
                first = false;
                write(out, v);
            }
            out.append(']');
        } else if (x instanceof JSONObject) {
            JSONObject o = (JSONObject) x;
            List<String> keys = new ArrayList<>();
            for (Iterator<String> it = o.keys(); it.hasNext(); ) keys.add(it.next());
            writeObject(out, keys, o::opt);
        } else if (x instanceof Map) {
            Map<?, ?> m = (Map<?, ?>) x;
            List<String> keys = new ArrayList<>();
            for (Object k : m.keySet()) {
                if (!(k instanceof String)) throw new AccountError("can't sign this value");
                keys.add((String) k);
            }
            writeObject(out, keys, m::get);
        } else {
            throw new AccountError("can't sign this value");
        }
    }

    private interface Getter { Object get(String key); }

    private static void writeObject(StringBuilder out, List<String> keys, Getter get) throws AccountError {
        keys.sort(AccountCrypto::byCodePoint);
        out.append('{');
        boolean first = true;
        for (String k : keys) {
            if (!first) out.append(',');
            first = false;
            quote(out, k);
            out.append(':');
            write(out, get.get(k));
        }
        out.append('}');
    }

    /** Python sorts str by code point; String.compareTo compares UTF-16 units. */
    static int byCodePoint(String a, String b) {
        int i = 0, j = 0;
        while (i < a.length() && j < b.length()) {
            int x = a.codePointAt(i), y = b.codePointAt(j);
            if (x != y) return Integer.compare(x, y);
            i += Character.charCount(x);
            j += Character.charCount(y);
        }
        return Integer.compare(a.length() - i, b.length() - j);
    }

    private static void quote(StringBuilder out, String s) {
        out.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': out.append("\\\""); break;
                case '\\': out.append("\\\\"); break;
                case '\n': out.append("\\n"); break;
                case '\r': out.append("\\r"); break;
                case '\t': out.append("\\t"); break;
                case '\b': out.append("\\b"); break;
                case '\f': out.append("\\f"); break;
                default:
                    if (c < 0x20 || c >= 0x7f) out.append(String.format(Locale.ROOT, "\\u%04x", (int) c));
                    else out.append(c);
            }
        }
        out.append('"');
    }

    // ------------------------------------------------------------------------------------------- device keys
    /** A device's public keys: sign (Ed25519) and box (X25519), 32 raw bytes each. */
    public static final class PublicKeys {
        public final byte[] sign;
        public final byte[] box;

        public PublicKeys(byte[] sign, byte[] box) throws AccountError {
            if (sign == null || box == null || sign.length != 32 || box.length != 32) {
                throw new AccountError("public keys are 32 bytes");
            }
            this.sign = sign.clone();
            this.box = box.clone();
        }

        /** Stable id of the device: derived from its signing key, so it can't be claimed by another key. */
        public String deviceId() {
            return "dev_" + hex(sha256(concat(PREFIX, ascii("device-id"), sign))).substring(0, 32);
        }

        public JSONObject toJson() {
            JSONObject o = new JSONObject();
            try {
                o.put("sign", b64(sign));
                o.put("box", b64(box));
            } catch (org.json.JSONException e) {
                throw new IllegalStateException(e);
            }
            return o;
        }

        public static PublicKeys fromJson(Object d) throws AccountError {
            if (!(d instanceof JSONObject)) throw new AccountError("bad keys");
            JSONObject o = (JSONObject) d;
            Object s = o.opt("sign"), b = o.opt("box");
            if (!(s instanceof String) || !(b instanceof String)) throw new AccountError("bad keys");
            return new PublicKeys(unb64((String) s), unb64((String) b));
        }

        public boolean same(PublicKeys other) { return other != null && equal(sign, other.sign) && equal(box, other.box); }
    }

    /** A device's private keys. toBytes() is only for the phone's protected storage (KeyVault). */
    public static final class DeviceKeys {
        private final byte[] signSeed;
        private final byte[] boxPrivate;
        public final PublicKeys publicKeys;
        public final String deviceId;

        private DeviceKeys(byte[] signSeed, byte[] boxPrivate) throws AccountError {
            try {
                this.signSeed = signSeed.clone();
                this.boxPrivate = boxPrivate.clone();
                publicKeys = new PublicKeys(Ed25519Sign.KeyPair.newKeyPairFromSeed(signSeed).getPublicKey(),
                        X25519.publicFromPrivate(boxPrivate));
            } catch (GeneralSecurityException e) {
                throw new AccountError("bad device keys");
            }
            deviceId = publicKeys.deviceId();
        }

        public static DeviceKeys generate() throws AccountError {
            return new DeviceKeys(random(32), X25519.generatePrivateKey());
        }

        /** Same layout as crypto.DeviceKeys.to_bytes(): version, 32-byte Ed25519 seed, 32-byte X25519 key. */
        public byte[] toBytes() { return concat(new byte[]{VERSION}, signSeed, boxPrivate); }

        public static DeviceKeys fromBytes(byte[] data) throws AccountError {
            if (data == null || data.length != 65 || data[0] != VERSION) {
                throw new AccountError("not device keys of this version");
            }
            return new DeviceKeys(Arrays.copyOfRange(data, 1, 33), Arrays.copyOfRange(data, 33, 65));
        }

        public byte[] sign(String ctx, byte[] message) throws AccountError {
            try {
                return new Ed25519Sign(signSeed).sign(framed(PREFIX, ascii("sign"), context(ctx), message));
            } catch (GeneralSecurityException e) {
                throw new AccountError("can't sign");
            }
        }

        /** Open a box sealed to this device's public key (seal()). */
        public byte[] open(byte[] sealed, String ctx, byte[] aad) throws AccountError {
            if (sealed == null || sealed.length < 1 + 32 + NONCE_SIZE + 16 || sealed[0] != VERSION) {
                throw new AccountError("can't open");
            }
            byte[] eph = Arrays.copyOfRange(sealed, 1, 33);
            byte[] shared;
            try {
                shared = X25519.computeSharedSecret(boxPrivate, eph);
            } catch (GeneralSecurityException | RuntimeException e) {
                throw new AccountError("can't open");
            }
            byte[] key = sealKey(shared, eph, publicKeys.box, ctx);
            try {
                return gcm(Cipher.DECRYPT_MODE, key, Arrays.copyOfRange(sealed, 33, 33 + NONCE_SIZE),
                        framed(Arrays.copyOfRange(sealed, 0, 33), context(ctx), aad),
                        Arrays.copyOfRange(sealed, 33 + NONCE_SIZE, sealed.length));
            } catch (GeneralSecurityException e) {
                throw new AccountError("can't open");
            }
        }
    }

    /** Throws AccountError unless signature is the device's signature of message for this context. */
    public static void verify(PublicKeys pub, String ctx, byte[] message, byte[] signature) throws AccountError {
        try {
            new Ed25519Verify(pub.sign).verify(signature, framed(PREFIX, ascii("sign"), context(ctx), message));
        } catch (GeneralSecurityException | RuntimeException e) {
            throw new AccountError("bad signature");
        }
    }

    private static byte[] sealKey(byte[] shared, byte[] eph, byte[] recipient, String ctx) throws AccountError {
        if (equal(shared, new byte[32])) throw new AccountError("can't open");  // a low-order public key
        try {
            return Hkdf.computeHkdf("HMACSHA256", shared, concat(eph, recipient),
                    framed(PREFIX, ascii("seal"), context(ctx)), 32);
        } catch (GeneralSecurityException e) {
            throw new AccountError("can't open");
        }
    }

    private static byte[] gcm(int mode, byte[] key, byte[] nonce, byte[] aad, byte[] data) throws GeneralSecurityException {
        Cipher c = Cipher.getInstance("AES/GCM/NoPadding");
        c.init(mode, new SecretKeySpec(key, "AES"), new GCMParameterSpec(128, nonce));
        c.updateAAD(aad);
        return c.doFinal(data);
    }

    /** Encrypt to a device: only it can open it, and only for this context (crypto.seal). */
    public static byte[] seal(PublicKeys recipient, byte[] plaintext, String ctx, byte[] aad) throws AccountError {
        byte[] eph = X25519.generatePrivateKey();
        byte[] ephPub, shared;
        try {
            ephPub = X25519.publicFromPrivate(eph);
            shared = X25519.computeSharedSecret(eph, recipient.box);
        } catch (GeneralSecurityException | RuntimeException e) {
            throw new AccountError("bad recipient key");
        }
        byte[] key = sealKey(shared, ephPub, recipient.box, ctx);
        byte[] head = concat(new byte[]{VERSION}, ephPub);
        byte[] nonce = random(NONCE_SIZE);
        try {
            return concat(head, nonce, gcm(Cipher.ENCRYPT_MODE, key, nonce, framed(head, context(ctx), aad), plaintext));
        } catch (GeneralSecurityException e) {
            throw new AccountError("can't seal");
        }
    }

    /** Encrypt with a 32-byte symmetric key, bound to a context and to aad (crypto.encrypt). */
    public static byte[] encrypt(byte[] key, byte[] plaintext, String ctx, byte[] aad) throws AccountError {
        byte[] head = {VERSION}, nonce = random(NONCE_SIZE);
        try {
            return concat(head, nonce, gcm(Cipher.ENCRYPT_MODE, key32(key), nonce, framed(head, context(ctx), aad), plaintext));
        } catch (GeneralSecurityException e) {
            throw new AccountError("can't encrypt");
        }
    }

    public static byte[] decrypt(byte[] key, byte[] data, String ctx, byte[] aad) throws AccountError {
        if (data == null || data.length < 1 + NONCE_SIZE + 16 || data[0] != VERSION) throw new AccountError("can't decrypt");
        try {
            return gcm(Cipher.DECRYPT_MODE, key32(key), Arrays.copyOfRange(data, 1, 1 + NONCE_SIZE),
                    framed(new byte[]{VERSION}, context(ctx), aad), Arrays.copyOfRange(data, 1 + NONCE_SIZE, data.length));
        } catch (GeneralSecurityException e) {
            throw new AccountError("can't decrypt");
        }
    }

    static byte[] key32(byte[] key) throws AccountError {
        if (key == null || key.length != 32) throw new AccountError("a key is 32 bytes");
        return key;
    }

    /** HKDF-SHA256 without a salt, as crypto.py uses it for keys that are random already. */
    static byte[] derive(byte[] key, byte[] info, int size) throws AccountError {
        try {
            return Hkdf.computeHkdf("HMACSHA256", key32(key), new byte[0], info, size);
        } catch (GeneralSecurityException e) {
            throw new AccountError("can't derive a key");
        }
    }

    // --------------------------------------------------------------------------------------------- recovery key
    /** The recovery key as the user writes it down: 55 letters in fours, with a checksum (crypto.recovery_code). */
    public static String recoveryCode(byte[] key) throws AccountError {
        return grouped(base32(concat(key32(key), recoveryCheck(key))));
    }

    private static byte[] recoveryCheck(byte[] key) {
        return Arrays.copyOf(sha256(concat(PREFIX, ascii("recovery"), key)), 2);
    }

    /** The key from a recovery code; spaces, dashes and case don't matter, 0/1/8 are read as O/I/B. */
    public static byte[] parseRecoveryCode(String code) throws AccountError {
        String text = (code == null ? "" : code).toUpperCase(Locale.ROOT).replaceAll("[ \\-\t\n]", "")
                .replace('0', 'O').replace('1', 'I').replace('8', 'B');
        if (!text.matches("[A-Z2-7]{55}")) throw new AccountError("That isn't a recovery code (check the letters).", 0, "recovery");
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        int bits = 0, value = 0;
        for (int i = 0; i < text.length(); i++) {
            value = ((value & 0xff) << 5) | B32.indexOf(text.charAt(i));
            bits += 5;
            if (bits >= 8) {
                out.write(value >>> (bits - 8));
                bits -= 8;
            }
        }
        byte[] raw = out.toByteArray(), key = Arrays.copyOf(raw, 32);
        if (!equal(Arrays.copyOfRange(raw, 32, 34), recoveryCheck(key))) {
            throw new AccountError("That isn't a recovery code (check the letters).", 0, "recovery");
        }
        return key;
    }

    /** The key that wraps the vault keys for recovery (crypto.recovery_wrap_key). */
    static byte[] recoveryWrapKey(byte[] recovery) throws AccountError {
        return derive(recovery, framed(PREFIX, ascii("recovery-wrap")), 32);
    }

    /** Keys made from the recovery key: they only sign the log entry that adds a recovered device. */
    static DeviceKeys recoverySigner(byte[] recovery) throws AccountError {
        byte[] seed = derive(recovery, framed(PREFIX, ascii("recovery-sign")), 64);
        return new DeviceKeys(Arrays.copyOf(seed, 32), Arrays.copyOfRange(seed, 32, 64));
    }

    // ------------------------------------------------------------------------------------------ server requests
    static byte[] requestMessage(String method, String path, String stamp, String nonce, byte[] body) {
        String head = method.toUpperCase(Locale.ROOT) + "\n" + path + "\n" + stamp + "\n" + nonce + "\n" + body.length + "\n";
        return concat(utf8(head), body);
    }

    /** The headers a device adds to each call to the account server (api.sign_request), without Authorization. */
    public static Map<String, String> signRequest(DeviceKeys keys, String method, String path, byte[] body, long now)
            throws AccountError {
        String stamp = Long.toString(now);
        String nonce = b64(random(16));
        byte[] proof = keys.sign("request", requestMessage(method, path, stamp, nonce, body));
        Map<String, String> h = new java.util.LinkedHashMap<>();
        h.put("X-Alice-Device", keys.deviceId);
        h.put("X-Alice-Time", stamp);
        h.put("X-Alice-Nonce", nonce);
        h.put("X-Alice-Proof", b64(proof));
        return h;
    }

    // ------------------------------------------------------------------------------------------------- helpers
    private static final String B32 = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

    /** A device's keys as the user compares them on two screens (client.fingerprint): 16 letters in fours. */
    public static String fingerprint(PublicKeys pub) {
        return grouped(base32(Arrays.copyOf(sha256(concat(ascii("ALICE-account-v1 fingerprint\0"), pub.sign, pub.box)), 10)));
    }

    /** Whether two fingerprints say the same; spaces, dashes and case don't matter (client._same_fingerprint). */
    static boolean sameFingerprint(String a, String b) {
        return a != null && b != null && plain(a).equals(plain(b));
    }

    private static String plain(String s) { return s.toUpperCase(Locale.ROOT).replaceAll("[^A-Z0-9]", ""); }

    private static String base32(byte[] d) {
        StringBuilder out = new StringBuilder();
        int bits = 0, value = 0;
        for (byte b : d) {
            value = (value << 8) | (b & 255);
            bits += 8;
            while (bits >= 5) {
                out.append(B32.charAt((value >>> (bits - 5)) & 31));
                bits -= 5;
            }
        }
        if (bits > 0) out.append(B32.charAt((value << (5 - bits)) & 31));
        return out.toString();
    }

    private static String grouped(String text) {
        StringBuilder grouped = new StringBuilder();
        for (int i = 0; i < text.length(); i += 4) {
            if (i > 0) grouped.append('-');
            grouped.append(text, i, Math.min(i + 4, text.length()));
        }
        return grouped.toString();
    }

    /** The server's base URL: https, or http on this machine only (client.check_url). */
    public static String checkUrl(String url) throws AccountError {
        String bad = "The account server address must look like https://example.com.";
        URI u;
        try {
            u = new URI(url == null ? "" : url.trim());
        } catch (Exception e) {
            throw new AccountError(bad, 0, "bad_url");
        }
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
        String host = u.getHost();
        if (!(scheme.equals("https") || scheme.equals("http")) || host == null || host.isEmpty() || u.getRawQuery() != null
                || u.getRawFragment() != null || u.getRawUserInfo() != null) {
            throw new AccountError(bad, 0, "bad_url");
        }
        host = host.toLowerCase(Locale.ROOT);
        boolean local = host.equals("localhost") || host.equals("127.0.0.1") || host.equals("[::1]") || host.equals("::1");
        if (scheme.equals("http") && !local) throw new AccountError("The account server must use https.", 0, "bad_url");
        String path = u.getRawPath() == null ? "" : u.getRawPath().replaceAll("/+$", "");
        return scheme + "://" + u.getRawAuthority() + path;
    }
}
