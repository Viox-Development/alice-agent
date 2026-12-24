package com.hayatexe.alice;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.webkit.WebResourceResponse;
import android.webkit.WebStorage;

import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewFeature;

import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

/**
 * The phone UI bundled in the app (#1214). The build copies the interface into the assets (scripts/bundle_phone_ui.py)
 * and it opens from https://appassets.androidplatform.net at once, PC or not. The page reaches its backend (today the PC's
 * core over /api/v1, at home or through the relay) with the addresses and key handed over here as window.ALICE_BACKEND,
 * which only pages of the app's own origin get (a document-start script, not the JavaScript bridge every frame sees).
 *
 * The PC's own page is still used when the bundle can't work: the phone reaches the PC through the ALICE account
 * (its tunnel carries the PC's page), the WebView is too old for document-start scripts, or the PC's ALICE is older than
 * the versioned API (no /api/v1/hello).
 */
final class PhoneUi {
    static final String TAG = "AlicePhoneUi";
    static final String ORIGIN = "https://appassets.androidplatform.net";
    static final String ENTRY = ORIGIN + "/ui/index.html";

    private PhoneUi() {}

    static boolean ours(String url) {
        return url != null && url.startsWith(ORIGIN + "/");
    }

    /**
     * Delete what the bundled page keeps on the phone (#1284): its IndexedDB (the chats kept for offline reading and
     * the outbox of messages not sent yet) and its local storage, for every backend. Used on signing out of the ALICE
     * account and when another PC replaces the paired one: the old chats' text must not stay behind. WebStorage wants
     * the main thread.
     */
    static void forgetPageData() {
        new Handler(Looper.getMainLooper()).post(() -> {
            try {
                WebStorage.getInstance().deleteOrigin(ORIGIN);
                Log.i(TAG, "the phone's copies of the chats were deleted");
            } catch (RuntimeException e) {
                Log.w(TAG, "could not delete the page's data", e);
            }
        });
    }

    /** Serves /ui/ and /static/ from the bundle; anything else on the origin is not found. */
    static WebViewAssetLoader loader(Context c) {
        Context app = c.getApplicationContext();
        return new WebViewAssetLoader.Builder()
                .addPathHandler("/ui/", path -> open(app, "ui/", path))
                .addPathHandler("/static/", path -> open(app, "static/", path))
                .build();
    }

    private static WebResourceResponse open(Context c, String folder, String path) {
        String asset = UiAssets.asset(folder, path);
        String mime = UiAssets.mime(path);
        Map<String, String> h = new HashMap<>();
        h.put("Cache-Control", "no-cache");
        h.put("X-Content-Type-Options", "nosniff");
        if (asset == null) return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", h, null);
        try {
            InputStream in = c.getAssets().open(asset);
            return new WebResourceResponse(mime, UiAssets.text(mime) ? "utf-8" : null, 200, "OK", h, in);
        } catch (IOException e) {
            Log.w(TAG, "not in the bundle: " + asset);
            return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", h, null);
        }
    }

    /** The bundle is in this APK (a build without Python would have none). */
    static boolean bundled(Context c) {
        try (InputStream in = c.getAssets().open(UiAssets.ROOT + "ui/index.html")) {
            return in.read() >= 0;
        } catch (IOException e) {
            return false;
        }
    }

    /**
     * Use the bundled UI? Makes a network request (the PC's hello): never on the main thread. When the PC can't be
     * reached the last answer counts, so the bundled UI opens offline with the chats kept on the phone.
     */
    static boolean use(Context c) {
        if (Prefs.cloud(c)) {  // the cloud only has its API: the bundled UI is the only way in
            boolean yes = WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT) && bundled(c);
            Log.i(TAG, yes ? "bundled UI: the cloud" : "the cloud needs the bundled UI and a WebView with document-start scripts");
            return yes;
        }
        if (Prefs.viaAccount(c)) { Log.i(TAG, "PC page: through the ALICE account"); return false; }
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) {
            Log.i(TAG, "PC page: this WebView has no document-start scripts");
            return false;
        }
        if (!bundled(c)) { Log.w(TAG, "PC page: the APK has no bundled UI"); return false; }
        int v1 = probe(Prefs.base(c), Prefs.token(c));
        if (v1 >= 0) Prefs.setCoreV1(c, v1 == 1);
        boolean yes = v1 == 1 || (v1 < 0 && Prefs.coreV1(c));
        Log.i(TAG, (yes ? "bundled UI" : "PC page: its ALICE has no /api/v1") + " (hello " + v1 + ")");
        return yes;
    }

    /** 1: the core speaks /api/v1; 0: it answered without it (an older ALICE); -1: no answer, or the key was
     *  refused (401/403: the PC's page then says so, and the last known answer stays). */
    static int probe(String base, String token) {
        if (base == null || base.isEmpty()) return -1;
        HttpURLConnection h = null;
        try {
            h = (HttpURLConnection) new URL(base + "/api/v1/hello").openConnection();
            h.setRequestProperty("X-Alice-Token", token);
            h.setConnectTimeout(2500);
            h.setReadTimeout(4000);
            int code = h.getResponseCode();
            if (code == 200) return 1;
            return code == 404 ? 0 : -1;
        } catch (Exception e) {
            return -1;
        } finally {
            if (h != null) h.disconnect();
        }
    }

    /** The cloud kind of window.ALICE_BACKEND: where the page's requests go (CloudWeb), the account and the server's name. */
    static JSONObject cloudConfig(Context c) {
        JSONObject o = new JSONObject();
        try {
            o.put("kind", "cloud");
            o.put("base", AccountHome.CLOUD_ORIGIN);
            o.put("app_version", MainActivity.BuildConfigVersion.name(c));
            o.put("app_code", Updater.versionCode(c));
            String account = "";
            try {
                account = AccountHome.client(c).account();
            } catch (Exception ignored) {
                // not signed in: the page shows its offline state
            }
            o.put("account", account);
            o.put("server", AccountHome.server(c));
        } catch (Exception ignored) { }
        return o;
    }

    /** window.ALICE_BACKEND for the page (backend.js): the PC's addresses and key, and this app's version. */
    static String script(Context c) {
        return backend(c) + "\n" + asset(c, LiveEvents.ASSET);
    }

    private static String asset(Context c, String name) {
        try (InputStream in = c.getAssets().open(name)) {
            return new String(TunnelWeb.readAll(in), StandardCharsets.UTF_8);
        } catch (IOException e) {
            Log.w(TAG, "not in the app: " + name);
            return "";
        }
    }

    private static String backend(Context c) {
        JSONObject o = new JSONObject();
        try {
            if (Prefs.cloud(c)) return "window.ALICE_BACKEND = Object.freeze(" + cloudConfig(c) + ");";
            o.put("kind", "pc");
            o.put("lan", Prefs.lan(c));
            o.put("relay", Prefs.relay(c));
            o.put("active", Prefs.base(c));
            o.put("token", Prefs.token(c));
            o.put("app_version", MainActivity.BuildConfigVersion.name(c));
            o.put("app_code", Updater.versionCode(c));
        } catch (Exception ignored) { }
        return "window.ALICE_BACKEND = Object.freeze(" + o + ");";
    }
}
