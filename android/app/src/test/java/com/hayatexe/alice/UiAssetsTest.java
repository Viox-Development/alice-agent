package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;
import static org.junit.Assert.assertTrue;

import java.io.File;

import org.junit.Test;

public class UiAssetsTest {
    @Test
    public void addressesMapToTheBundle() {
        assertEquals("phone-ui/ui/index.html", UiAssets.asset("ui/", "index.html"));
        assertEquals("phone-ui/static/i18n/tr.js", UiAssets.asset("static/", "i18n/tr.js"));
    }

    @Test
    public void nothingOutsideTheBundle() {
        assertNull(UiAssets.asset("static/", "../tunnel.js"));
        assertNull(UiAssets.asset("static/", "/etc/x"));
        assertNull(UiAssets.asset("static/", "a//b.js"));
        assertNull(UiAssets.asset("static/", "a\\b.js"));
        assertNull(UiAssets.asset("static/", "m.js?x=1"));
        assertNull(UiAssets.asset("static/", ""));
    }

    @Test
    public void typesThePageNeeds() {
        assertEquals("text/javascript", UiAssets.mime("m.js"));
        assertEquals("text/css", UiAssets.mime("dm.CSS"));
        assertEquals("font/woff2", UiAssets.mime("Geist.woff2"));
        assertEquals("image/webp", UiAssets.mime("loader.webp"));
        assertEquals("text/html", UiAssets.mime("index.html"));
        assertTrue(UiAssets.text("text/javascript"));
    }

    /** The build put the bundle into the assets (task bundlePhoneUi): the page and the scripts it loads first. */
    @Test
    public void theBundleIsBuilt() {
        File root = new File("build/generated/phone-ui/phone-ui");
        for (String f : new String[]{"ui/index.html", "static/m.js", "static/backend.js", "static/i18n.js",
                "static/bundle-boot.js", "bundle.json"}) {
            assertTrue("missing from the bundle: " + f, new File(root, f).isFile());
        }
    }
}
