package com.hayatexe.alice;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;

import java.net.HttpURLConnection;
import java.net.URL;

/** Connection details: the local address of ALICE on the computer (http://192.168.1.24:8765), the relay server's
 *  address for reaching it from outside the home if there is one (https://alice-relay.….workers.dev), and the phone key. */
final class Prefs {
    private static final String NAME = "alice";
    /** The account server every ALICE uses unless its owner names another one: alice.account.client.DEFAULT_SERVER
     *  (tests/test_account_panel.py keeps the two together). */
    static final String DEFAULT_SERVER = "https://204-216-213-242.sslip.io";

    private Prefs() {}

    private static SharedPreferences sp(Context c) {
        return c.getSharedPreferences(NAME, Context.MODE_PRIVATE);
    }

    /** The address in use now: local at home, the relay when out (pick() chooses). */
    private static volatile String active = null;

    static String lan(Context c) { return sp(c).getString("base", ""); }
    static String relay(Context c) { return sp(c).getString("relay", ""); }
    static String base(Context c) { String a = active; return a != null ? a : lan(c); }
    static boolean viaRelay(Context c) { String r = relay(c); return !r.isEmpty() && r.equals(active); }
    /** Going through the ALICE account: signed, end-to-end encrypted, from anywhere (AccountHome). */
    static boolean viaAccount(Context c) { return AccountHome.ORIGIN.equals(base(c)); }
    /** Chatting with the account server's cloud (CloudWeb): the bundled UI and the signed cloud API, no PC. */
    static boolean cloud(Context c) { return AccountHome.cloud(c); }

    /** Which address: the computer directly first (fast on the same network), otherwise the ALICE account if the
     *  phone is signed in to one, otherwise the relay server. Makes a network request: never on the main thread. */
    static String pick(Context c) {
        if (AccountHome.cloud(c)) { active = AccountHome.CLOUD_ORIGIN; return active; }  // no PC to choose between
        String lan = lan(c), relay = relay(c);
        boolean account = AccountHome.ready(c);
        if (!account && relay.isEmpty()) active = lan;
        else if (!lan.isEmpty() && !token(c).isEmpty() && reachable(lan + "/api/state", token(c), 1500)) active = lan;
        else if (account) active = AccountHome.ORIGIN;
        else active = relay;
        return active;
    }

    private static boolean reachable(String url, String tok, int ms) {
        HttpURLConnection h = null;
        try {
            h = (HttpURLConnection) new URL(url).openConnection();
            h.setRequestProperty("X-Alice-Token", tok);  // the key goes in a header, not in the address
            h.setConnectTimeout(ms);
            h.setReadTimeout(ms + 1500);
            return h.getResponseCode() == 200;
        } catch (Exception e) {
            return false;
        } finally {
            if (h != null) h.disconnect();
        }
    }
    static String token(Context c) { return sp(c).getString("token", ""); }
    static boolean configured(Context c) { return (!lan(c).isEmpty() && !token(c).isEmpty()) || AccountHome.ready(c); }

    /** The PC's ALICE answered /api/v1/hello last time it was asked (PhoneUi): the bundled UI can talk to it. Unknown
     *  until a hello came back: an older ALICE has no /api/v1, and the bundled UI couldn't talk to it. */
    static boolean coreV1(Context c) { return sp(c).getBoolean("core_v1", false); }
    static void setCoreV1(Context c, boolean on) { sp(c).edit().putBoolean("core_v1", on).apply(); }

    static boolean notifications(Context c) { return sp(c).getBoolean("notify", true); }
    static void setNotifications(Context c, boolean on) { sp(c).edit().putBoolean("notify", on).apply(); }

    static double lastEventTs(Context c) { return Double.longBitsToDouble(sp(c).getLong("last_event", 0)); }
    static void setLastEventTs(Context c, double ts) { sp(c).edit().putLong("last_event", Double.doubleToLongBits(ts)).apply(); }

    /** The address "alice phone" shows (http://ip:port/m?t=key[&r=relay]) or alice://connect?url=..., or null when raw is
     *  neither. */
    private static Uri pairing(String raw) {
        if (raw == null) return null;
        Uri u = Uri.parse(raw.trim());
        if (u.isOpaque()) return null;
        if ("alice".equals(u.getScheme()) && u.getQueryParameter("url") != null) u = Uri.parse(u.getQueryParameter("url"));
        if (u.isOpaque() || u.getHost() == null || !("http".equals(u.getScheme()) || "https".equals(u.getScheme()))) return null;
        String t = u.getQueryParameter("t");
        return t == null || t.length() < 16 ? null : u;
    }

    private static String address(Uri u) { return u.getScheme() + "://" + u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : ""); }

    /** The computer a pairing address names, for asking about it; "" when raw isn't one. */
    static String hostOf(String raw) {
        Uri u = pairing(raw);
        return u == null ? "" : u.getHost() + (u.getPort() > 0 ? ":" + u.getPort() : "");
    }

    /** raw names the computer and key the phone already uses. */
    static boolean isPaired(Context c, String raw) {
        Uri u = pairing(raw);
        if (u == null || !address(u).equals(lan(c)) || !token(c).equals(u.getQueryParameter("t"))) return false;
        String r = u.getQueryParameter("r");
        return r == null || r.replaceAll("/+$", "").equals(relay(c));
    }

    /** Save a pairing address the user gave: scanned, pasted, or offered from outside and said yes to (SetupActivity). */
    static boolean saveFromUrl(Context c, String raw) {
        Uri u = pairing(raw);
        if (u == null) return false;
        String t = u.getQueryParameter("t"), base = address(u);
        String r = u.getQueryParameter("r");
        if (r != null && !r.startsWith("https://")) r = null;  // the relay only over an encrypted connection
        if (r != null) while (r.endsWith("/")) r = r.substring(0, r.length() - 1);
        SharedPreferences.Editor e = sp(c).edit().putString("base", base).putString("token", t);
        if (!t.equals(token(c))) e.remove("core_v1");  // another PC: ask it again
        if (r != null) e.putString("relay", r);
        else if (!base.startsWith("https://")) e.remove("relay");
        e.apply();
        active = null;
        return true;
    }

    static void clear(Context c) { sp(c).edit().remove("base").remove("token").remove("relay").remove("core_v1").apply(); active = null; }

    static String appUrl(Context c) {
        if (cloud(c)) return PhoneUi.ENTRY;  // the cloud has no page of its own: the bundled UI
        if (viaAccount(c)) return AccountHome.ORIGIN + "/m";  // the PC adds the phone key itself
        String r = relay(c);
        return base(c) + "/m?t=" + Uri.encode(token(c)) + (r.isEmpty() ? "" : "&r=" + Uri.encode(r));
    }

    /** The address "alice phone" gave, as Setup shows it; empty when the phone only uses the ALICE account. */
    static String lanUrl(Context c) {
        if (lan(c).isEmpty() || token(c).isEmpty()) return "";
        String r = relay(c);
        return lan(c) + "/m?t=" + Uri.encode(token(c)) + (r.isEmpty() ? "" : "&r=" + Uri.encode(r));
    }
}
