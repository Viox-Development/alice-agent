package com.hayatexe.alice;

import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import org.junit.Test;

/** #1275: only ALICE's exact origin is "ours" (stays in the WebView with the AliceNative bridge). */
public class OriginsTest {
    @Test
    public void theSameOriginIsOurs() {
        assertTrue(Origins.same("http://192.168.1.5:8080", "http://192.168.1.5:8080/m?t=x#chat"));
        assertTrue(Origins.same("http://192.168.1.5:8080", "http://192.168.1.5:8080"));
        assertTrue(Origins.same("https://relay.example.com", "https://RELAY.example.com/x"));
        assertTrue(Origins.same("https://relay.example.com", "https://relay.example.com:443/x"));
        assertTrue(Origins.same("https://pc.alice.invalid", "https://pc.alice.invalid/m"));
    }

    @Test
    public void withoutEncryptionOnlyNearby() {
        for (String h : new String[]{"192.168.1.24", "10.0.0.2", "172.16.0.1", "172.31.9.9", "127.0.0.1", "169.254.3.4", "100.101.102.103",
                "my-pc", "MY-PC.local", "pc.lan", "pc.tail1234.ts.net", "[fd7a:115c::1]", "[fe80::1]", "::1"}) assertTrue(h, Origins.nearby(h));
        for (String h : new String[]{"", null, "8.8.8.8", "172.32.0.1", "100.128.0.1", "192.169.1.1", "example.com", "192.168.1.5.example.com",
                "local.example.com", "2130706433", "0x7f000001", "[2001:db8::1]"}) assertFalse(h, Origins.nearby(h));
    }

    @Test
    public void lookAlikesAreNotOurs() {
        // The two from the issue: a longer host, and userinfo hiding the real host.
        assertFalse(Origins.same("https://relay.example.com", "https://relay.example.com.evil.io/x"));
        assertFalse(Origins.same("http://192.168.1.5:8080", "http://192.168.1.5:8080@evil.example/"));
        assertFalse(Origins.same("http://192.168.1.5:8080", "http://user:pw@192.168.1.5:8080/"));
        // Another port, another scheme, another host.
        assertFalse(Origins.same("http://192.168.1.5:8080", "http://192.168.1.5:8081/"));
        assertFalse(Origins.same("http://192.168.1.5:8080", "http://192.168.1.5/"));
        assertFalse(Origins.same("https://relay.example.com", "http://relay.example.com/"));
        assertFalse(Origins.same("http://192.168.1.5:8080", "http://192.168.1.50:8080/"));
        assertFalse(Origins.same("http://192.168.1.5:8080", "javascript:alert(1)"));
        assertFalse(Origins.same("http://192.168.1.5:8080", "http://192.168.1.5:8080\\@evil.example/"));
    }

    @Test
    public void noAddressSetMatchesNothing() {
        // With startsWith(""), every page used to be ALICE's before the phone was paired.
        assertFalse(Origins.same("", "https://evil.example/"));
        assertFalse(Origins.same(null, "https://evil.example/"));
        assertFalse(Origins.same("http://192.168.1.5:8080", null));
        assertFalse(Origins.same("file:///android_asset", "file:///android_asset/offline.html"));
    }

    @Test
    public void onlyTheBundledOfflinePage() {
        assertTrue(Origins.offlinePage("file:///android_asset/offline.html?host=x&why=y"));
        assertTrue(Origins.offlinePage("file:///android_asset/offline.html"));
        assertFalse(Origins.offlinePage("file:///android_asset/offline.html.evil"));
        assertFalse(Origins.offlinePage("file:///sdcard/Download/offline.html"));
        assertFalse(Origins.offlinePage("https://evil.example/file:///android_asset/offline.html"));
        assertFalse(Origins.offlinePage(null));
    }

    @Test
    public void aPageInsideThePageIsNotLoaded() {
        String page = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8";
        assertTrue(Origins.innerPage(false, page));
        assertFalse(Origins.innerPage(true, page));  // the page itself
        assertFalse(Origins.innerPage(false, "*/*"));  // what the page fetches
        assertFalse(Origins.innerPage(false, "image/avif,image/webp,*/*;q=0.8"));
        assertFalse(Origins.innerPage(false, null));
    }
}
