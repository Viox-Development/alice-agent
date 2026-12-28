package com.hayatexe.alice;

import java.net.URI;
import java.util.Locale;

/** Is an address one of ALICE's own pages? Plain Java (java.net.URI), so the JVM unit tests can check it.
 *  A string prefix is not enough (#1275): "https://relay.example.com" is a prefix of
 *  "https://relay.example.com.evil.io/" and of "http://192.168.1.5:8080@evil.example/" (userinfo, the host is
 *  evil.example). Such a page would open inside the app with the AliceNative and AliceTunnel bridges. */
final class Origins {
    private Origins() {}

    /** The page the app shows when it can't reach ALICE (MainActivity.showOffline): bundled in the APK. */
    static final String OFFLINE_PAGE = "file:///android_asset/offline.html";

    /** True when url has exactly base's origin: same scheme, host and port, and no user name or password in it. */
    static boolean same(String base, String url) {
        URI b = parse(base), u = parse(url);
        if (b == null || u == null) return false;
        if (b.getRawUserInfo() != null || u.getRawUserInfo() != null) return false;
        String scheme = lower(b.getScheme());
        if (!"http".equals(scheme) && !"https".equals(scheme)) return false;
        return scheme.equals(lower(u.getScheme()))
                && lower(b.getHost()).equals(lower(u.getHost()))
                && port(b) == port(u);
    }

    /** The bundled offline page (it can ask to retry or to change the connection), and nothing else under file:. */
    static boolean offlinePage(String url) {
        if (url == null) return false;
        if (!url.startsWith(OFFLINE_PAGE)) return false;
        String rest = url.substring(OFFLINE_PAGE.length());
        return rest.isEmpty() || rest.charAt(0) == '?' || rest.charAt(0) == '#';
    }

    /** A request for a page inside a page. ALICE's screens have none that comes from an address, and Android puts the
     *  AliceNative bridge into every frame, so such a page isn't loaded at all. */
    static boolean innerPage(boolean mainFrame, String accept) {
        return !mainFrame && accept != null && accept.trim().toLowerCase(Locale.ROOT).startsWith("text/html");
    }

    private static URI parse(String s) {
        if (s == null || s.isEmpty()) return null;
        try {
            URI u = new URI(s);
            // An authority Java can't split into host and port (e.g. "a_b.example") has no host: never ours.
            return u.isAbsolute() && u.getHost() != null ? u : null;
        } catch (Exception e) {
            return null;
        }
    }

    private static int port(URI u) {
        if (u.getPort() != -1) return u.getPort();
        return "https".equals(lower(u.getScheme())) ? 443 : 80;
    }

    private static String lower(String s) {
        return s == null ? "" : s.toLowerCase(Locale.ROOT);
    }
}
