package com.hayatexe.alice.account;

import java.io.UnsupportedEncodingException;
import java.net.URLDecoder;
import java.net.URLEncoder;
import java.util.HashMap;
import java.util.Map;

/**
 * The alice:// addresses of the account, in a QR code or from the browser (alice/account/client.py):
 *
 * alice://join?s=server&amp;i=invitation&amp;k=key&amp;r=root: a device of the account shows it, a new one signs in with it; root
 * names the account by the first entry of its device log;
 * alice://approve?d=device&amp;c=code&amp;f=fingerprint: a waiting device shows it, one of the account's lets it in;
 * alice://linked?link=...&amp;code=...: the sign-in page in the browser is done.
 */
public final class AliceLink {
    public final String what;
    public String server = "", invite = "", device = "", code = "", fingerprint = "", link = "", root = "";
    byte[] key;

    private AliceLink(String what) { this.what = what; }

    /** null when text is none of them, or a damaged one. */
    public static AliceLink parse(String text) {
        String t = text == null ? "" : text.trim();
        if (!t.startsWith("alice://") || t.length() > 2000) return null;
        int q = t.indexOf('?');
        if (q < 0) return null;
        String host = t.substring("alice://".length(), q).replaceAll("/+$", "");
        Map<String, String> f = new HashMap<>();
        for (String part : t.substring(q + 1).split("#", 2)[0].split("&")) {
            int eq = part.indexOf('=');
            if (eq <= 0) continue;
            try {
                f.put(part.substring(0, eq), URLDecoder.decode(part.substring(eq + 1), "UTF-8"));
            } catch (UnsupportedEncodingException | IllegalArgumentException e) {
                return null;
            }
        }
        AliceLink a = new AliceLink(host);
        try {
            switch (host) {
                case "join":
                    a.server = AccountClient.today(AccountCrypto.checkUrl(f.get("s")));
                    a.invite = field(f, "i", "[A-Za-z0-9_-]{8,64}");
                    a.key = AccountCrypto.key32(AccountCrypto.unb64(f.get("k")));
                    a.root = AccountCrypto.hex(AccountCrypto.key32(AccountCrypto.unb64(f.get("r"))));
                    return a;
                case "approve":
                    a.device = field(f, "d", "dev_[0-9a-f]{32}");
                    a.code = field(f, "c", "[A-Za-z0-9 -]{4,32}");
                    a.fingerprint = field(f, "f", "[A-Z2-7-]{16,24}");
                    return a;
                case "linked":
                    a.link = field(f, "link", "[A-Za-z0-9_-]{8,64}");
                    a.code = field(f, "code", "[A-Za-z0-9 -]{4,32}");
                    return a;
                default:
                    return null;
            }
        } catch (AccountError e) {
            return null;
        }
    }

    private static String field(Map<String, String> f, String name, String pattern) throws AccountError {
        String v = f.get(name);
        if (v == null || !v.matches(pattern)) throw new AccountError("That isn't a code from ALICE.");
        return v;
    }

    static String approve(String device, String code, String fingerprint) {
        try {
            return "alice://approve?d=" + device + "&c=" + URLEncoder.encode(code, "UTF-8") + "&f=" + fingerprint;
        } catch (UnsupportedEncodingException e) {
            throw new IllegalStateException(e);
        }
    }
}
