package com.hayatexe.alice;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.NotificationManager;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Color;
import android.net.ConnectivityManager;
import android.net.NetworkCapabilities;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.PowerManager;
import android.os.VibrationEffect;
import android.os.Vibrator;
import android.provider.Settings;
import android.speech.RecognitionListener;
import android.speech.RecognizerIntent;
import android.speech.SpeechRecognizer;
import android.speech.tts.TextToSpeech;
import android.speech.tts.UtteranceProgressListener;
import android.view.WindowManager;
import android.view.View;
import android.view.Window;
import android.webkit.JavascriptInterface;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import androidx.webkit.ScriptHandler;
import androidx.webkit.WebViewAssetLoader;
import androidx.webkit.WebViewCompat;
import androidx.webkit.WebViewFeature;

import org.json.JSONObject;

import java.io.ByteArrayInputStream;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Locale;

/**
 * The ALICE phone app: opens the phone interface full screen and gives the page the window.AliceNative bridge (speech
 * recognition, vibration, notifications, theme, connection settings). The interface is the one bundled in the app
 * (PhoneUi, #1214), talking to the PC's ALICE through its versioned API; the PC's own page (/m) when the bundle can't
 * be used (PhoneUi.use says when).
 */
public class MainActivity extends Activity {
    private static final int REQ_FILE = 11, REQ_MIC = 12, REQ_NOTIFY = 13, REQ_LIVE_MIC = 14;

    private WebView web;
    private TunnelWeb tunnelWeb;
    private CloudWeb cloudWeb;
    private ValueCallback<Uri[]> fileCb;
    private SpeechRecognizer speech;
    private NativeMic mic;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private boolean pageFailed;
    private TextToSpeech tts;
    private boolean ttsReady;
    private String pendingSpeech;
    private String pendingCall;  // a call opened from a notification: handed to the page once it loads
    private WebViewAssetLoader assets;
    private LiveEvents events;
    private ScriptHandler backendScript;  // window.ALICE_BACKEND for the bundled UI

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        CrashLog.install(this);  // if it crashes, the details are shown at the next launch (CrashLog)
        boolean asked = handleLink(getIntent());
        if (!Prefs.configured(this)) {
            if (!asked) startActivity(new Intent(this, SetupActivity.class));
            finish();
            return;
        }
        setupWeb();
        Updater.listener = (json) -> js("aliceUpdate", json);
        askNotificationPermission();
        EventService.start(this);
        if (!getIntent().hasExtra("call_id")) offerFullScreenCalls();  // not over a call that is coming in
        load(getIntent());
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        if (handleLink(intent)) return;
        if (web == null) { recreate(); return; }
        load(intent);
    }

    /** Opened from the QR code's http://ip:port/m?t=... or an alice://connect link. Any web page or app can open those, so
     *  the address is only offered: SetupActivity names the computer and asks. true: it is asking. */
    private boolean handleLink(Intent i) {
        if (i == null || !Intent.ACTION_VIEW.equals(i.getAction()) || i.getData() == null) return false;
        String raw = i.getData().toString();
        i.setData(null);  // once: not again when the screen is made anew
        if (Prefs.hostOf(raw).isEmpty() || Prefs.isPaired(this, raw)) return false;
        startActivity(new Intent(this, SetupActivity.class).putExtra("change", Prefs.configured(this)).putExtra(SetupActivity.OFFERED, raw));
        return true;
    }

    private void load(Intent i) {
        String callId = i != null ? i.getStringExtra("call_id") : null;
        if (callId != null && Calls.takeOnce(this, i.getStringExtra("call_once"))) {  // from ALICE's notification
            Calls.cancel(this);
            overLockScreen(true);
            try {
                pendingCall = new JSONObject().put("id", callId).put("action", i.getStringExtra("call_action")).toString();
            } catch (Exception ignored) { }
            i.removeExtra("call_id");
            if (onOurPage() && !pageFailed) { deliverCall(); return; }
        }
        String tab = i != null ? i.getStringExtra("tab") : null;
        if (tab != null && onOurPage()) {
            web.evaluateJavascript("window.show && show(" + JSONObject.quote(tab) + ")", null);
            return;
        }
        pageFailed = false;
        // At home straight to the computer, otherwise through the relay server (Prefs.pick makes a network request).
        open(tab);
    }

    /** A call shows over the lock screen; nothing else of the app does. */
    private void overLockScreen(boolean on) {
        if (Build.VERSION.SDK_INT >= 27) { setShowWhenLocked(on); setTurnScreenOn(on); }
    }

    /** Pick the address, then the bundled UI or the PC's page (network requests: off the main thread). */
    private void open(String tab) {
        new Thread(() -> {
            if (WebViewAge.tooOld(this)) {  // every page of ALICE's would stay blank
                ui.post(() -> showOffline(getString(R.string.webview_old), true));
                return;
            }
            Prefs.pick(this);
            boolean bundled = PhoneUi.use(this);
            if (Prefs.cloud(this) && !bundled) {  // the cloud has no page of its own to fall back to
                ui.post(() -> showOffline(getString(R.string.cloud_needs_ui)));
                return;
            }
            String page;
            try {
                page = bundled ? PhoneUi.ENTRY : Prefs.appUrl(this);
            } catch (Lan.NotProved e) {
                ui.post(() -> { showOffline(lanText(e.why)); askLan(e.why); });
                return;
            }
            String url = page + (tab != null ? "#" + tab : "");
            ui.post(() -> {
                if (web == null) return;
                pageFailed = false;
                web.getSettings().setAllowFileAccess(false);
                if (bundled && !setBackend()) { showOffline(getString(R.string.webview_old), true); return; }
                web.loadUrl(url);
            });
            if (bundled) checkLan();
        }, "alice-pick").start();
    }

    /** The bundled UI opens with what it kept, also when the PC's address gets nothing from the phone: say why. */
    private void checkLan() {
        if (Prefs.cloud(this) || !Prefs.base(this).startsWith("http://")) return;
        LanProof.Answer a = Lan.ask(this);
        if (!Lan.allowed(this, a)) ui.post(() -> askLan(a));
    }

    private String lanText(LanProof.Answer a) {
        String host = Prefs.hostOf(Prefs.lanUrl(this));
        return a == LanProof.Answer.NONE ? getString(R.string.unreachable)
                : getString(a == LanProof.Answer.OLD ? R.string.lan_old_text : R.string.lan_other_text, host);
    }

    private String lanAsked = "";  // said once per network while the app is in front, not at every try

    /** Something at the PC's address didn't show that it is the paired PC. An older ALICE can't: then the user says whether
     *  it is theirs, for this network only. Anything else is only told. */
    private void askLan(LanProof.Answer a) {
        String now = a + " " + Lan.where(this);
        if (a == LanProof.Answer.NONE || now.equals(lanAsked) || isFinishing() || isDestroyed()) return;
        lanAsked = now;
        if (a == LanProof.Answer.OLD) {
            Views.ask(this, getString(R.string.lan_old_title), lanText(a), R.string.setup_connect, () -> {
                Lan.trust(this);
                open(null);
            }, null);
        } else {
            Views.ask(this, getString(R.string.lan_other_title), lanText(a), R.string.setup_change,
                    () -> startActivity(new Intent(this, SetupActivity.class).putExtra("change", true)), null);
        }
    }

    /** Every request of the page to the PC's home address passes here first: null when the PC there is the paired one (on
     *  the network the phone is in now), else the refusal the page gets instead. The question itself carries nothing. */
    private WebResourceResponse lanGate(WebResourceRequest r) {
        String url = r.getUrl().toString(), lan = Prefs.lan(this);
        if (!lan.startsWith("http://") || !Origins.same(lan, url) || LanProof.PATH.equals(r.getUrl().getPath())) return null;
        LanProof.Answer a = Lan.ask(this);
        if (Lan.allowed(this, a)) return null;
        ui.post(() -> {
            if (r.isForMainFrame()) showOffline(lanText(a));
            askLan(a);
        });
        return refused();
    }

    private static WebResourceResponse refused() {
        return new WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", Collections.emptyMap(), new ByteArrayInputStream(new byte[0]));
    }

    /** Hand the bundled UI its backend before any of its scripts run, for the app's own origin only. */
    private boolean setBackend() {
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)) return false;
        if (backendScript != null) backendScript.remove();
        backendScript = WebViewCompat.addDocumentStartJavaScript(web, PhoneUi.script(this), Collections.singleton(PhoneUi.ORIGIN));
        return true;
    }

    /** The page now open is ALICE's: the bundled UI or the PC's page. */
    private boolean onOurPage() {
        return ours(web == null ? null : web.getUrl());
    }

    /** ALICE's own address: the bundled UI, or exactly the origin of the address in use (#1275: never a prefix). */
    private boolean ours(String url) {
        return url != null && (PhoneUi.ours(url) || Origins.same(Prefs.base(this), url));
    }

    /** The main frame's address, kept up to date from the WebView's callbacks; the bridge reads it off the UI thread. */
    private volatile String pageUrl;

    /** The bridge only acts for ALICE's own pages and the bundled offline page, whatever page got loaded (#1275). It can't
     *  see which frame calls: a page inside the page never loads (Origins.innerPage), and the ones ALICE's screens write
     *  themselves run no scripts (prism.js, dm.js). */
    private boolean bridgeAllowed() {
        String u = pageUrl;
        return ours(u) || Origins.offlinePage(u);
    }

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    private void setupWeb() {
        web = new WebView(this);
        web.setBackgroundColor(getColor(R.color.bg));
        setContentView(Views.inside(this, web));
        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setAllowFileAccess(false);
        s.setTextZoom(100);
        s.setUserAgentString(s.getUserAgentString() + " ALICEApp/" + BuildConfigVersion.name(this));
        // The bundled UI is https (its own origin); the PC at home answers over plain http on the local network.
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        assets = PhoneUi.loader(this);
        web.addJavascriptInterface(new Bridge(), "AliceNative");
        tunnelWeb = new TunnelWeb(this);
        web.addJavascriptInterface(tunnelWeb.bodies, "AliceTunnel");
        cloudWeb = new CloudWeb(this, tunnelWeb.bodies);
        events = new LiveEvents(tunnelWeb::events, cloudWeb::events);
        events.attach(web);
        web.setWebViewClient(new WebViewClient() {
            @Override
            public WebResourceResponse shouldInterceptRequest(WebView v, WebResourceRequest r) {
                // Away from home over the ALICE account: the page's requests go to the PC through the tunnel.
                if (Origins.innerPage(r.isForMainFrame(), r.getRequestHeaders().get("Accept"))) return refused();
                if (PhoneUi.ours(r.getUrl().toString())) return assets.shouldInterceptRequest(r.getUrl());
                WebResourceResponse no = lanGate(r);
                if (no != null) return no;
                // The cloud chat: signed with this phone's keys and sent to the account server (CloudWeb).
                if (CloudWeb.ours(r.getUrl())) return cloudWeb.intercept(r);
                return tunnelWeb.intercept(r, () -> ui.post(() -> showOffline(getString(R.string.account_unreachable))));
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                // ALICE's own pages open in the app, outside links in the browser.
                if (ours(u.toString())) return false;
                try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
                return true;
            }

            @Override
            public void onPageStarted(WebView v, String url, android.graphics.Bitmap favicon) {
                pageUrl = url;
            }

            @Override
            public void doUpdateVisitedHistory(WebView v, String url, boolean isReload) {
                pageUrl = url;
            }

            @Override
            public void onPageFinished(WebView v, String url) {
                if (ours(url)) ui.postDelayed(MainActivity.this::deliverCall, 600);
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) showOffline(String.valueOf(e.getDescription()));
            }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override
            public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                if (fileCb != null) fileCb.onReceiveValue(null);
                fileCb = cb;
                try {
                    Intent pick = p.createIntent();
                    // createIntent leaves this out, so an input with "multiple" let the user pick only one file
                    if (p.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                    if (p.isCaptureEnabled() && p.getAcceptTypes().length > 0 && p.getAcceptTypes()[0].startsWith("audio")) {
                        pick = new Intent(android.provider.MediaStore.Audio.Media.RECORD_SOUND_ACTION);
                    }
                    startActivityForResult(pick, REQ_FILE);
                } catch (Exception ex) {
                    try { startActivityForResult(p.createIntent(), REQ_FILE); } catch (Exception ex2) { fileCb = null; return false; }
                }
                return true;
            }

            @Override
            public void onPermissionRequest(PermissionRequest r) {
                // If the page asks for the microphone (the browser route), it depends on the app's permission.
                ui.post(() -> {
                    String from = String.valueOf(r.getOrigin());
                    if (!Origins.same(PhoneUi.ORIGIN, from) && !Origins.same(Prefs.base(MainActivity.this), from)) {
                        r.deny();
                    } else if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                        r.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
                    } else {
                        r.deny();
                        requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
                    }
                });
            }
        });
    }

    private void deliverCall() {
        if (pendingCall == null || web == null) return;
        String js = "window.aliceCallIntent && aliceCallIntent(" + pendingCall + ")";
        pendingCall = null;
        web.evaluateJavascript(js, null);
    }

    /** If the computer can't produce audio during a call, the phone's own voice reads ALICE's sentence. */
    private String speechTag;

    private void speakNow(String text) {
        if (tts == null) {
            pendingSpeech = text;
            tts = new TextToSpeech(this, st -> {
                ttsReady = st == TextToSpeech.SUCCESS;
                if (ttsReady) {
                    if (speechTag != null) tts.setLanguage(Locale.forLanguageTag(speechTag));  // else the phone's own
                    tts.setOnUtteranceProgressListener(new UtteranceProgressListener() {
                        @Override public void onStart(String id) { }
                        @Override public void onDone(String id) { spoke(); }
                        @Override public void onError(String id) { spoke(); }
                    });
                }
                String t = pendingSpeech;
                pendingSpeech = null;
                if (t != null) speakNow(t);
            });
            return;
        }
        if (!ttsReady) { spoke(); return; }
        tts.speak(text, TextToSpeech.QUEUE_FLUSH, null, "alice-" + System.nanoTime());
    }

    private void spoke() {
        ui.post(() -> { if (web != null) web.evaluateJavascript("window.aliceSpoke && aliceSpoke()", null); });
    }

    /** The computer couldn't be reached: the app's small built-in error page (retry / change the address). */
    private void showOffline(String why) { showOffline(why, false); }

    /** old: it isn't the computer, the phone's WebView has to be updated first. */
    private void showOffline(String why, boolean old) {
        if (pageFailed || web == null) return;
        pageFailed = true;
        String host = Uri.parse(Prefs.base(this)).getHost();
        web.loadUrl("file:///android_asset/offline.html?host=" + Uri.encode(host == null ? "" : host) + "&why=" + Uri.encode(why) + (old ? "&old=1" : ""));
        web.getSettings().setAllowFileAccess(true);
    }

    @Override
    public void onBackPressed() {
        if (web == null) { super.onBackPressed(); return; }
        web.evaluateJavascript("window.aliceBack ? String(window.aliceBack()) : 'false'", v -> {
            if (!"\"true\"".equals(v) && !"true".equals(v)) moveTaskToBack(true);
        });
    }

    /** Is the app in front: can the update confirmation open directly, or must it be asked in a notification. */
    static volatile boolean visible;

    @Override
    protected void onPause() {
        visible = false;
        super.onPause();
    }

    @Override
    protected void onResume() {
        super.onResume();
        visible = true;
        Updater.check(this, false);
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(EventService.ID_ALERT_GROUP);
        if (web != null) web.evaluateJavascript("document.dispatchEvent(new Event('visibilitychange'))", null);
        lanAsked = "";
        if (web != null) new Thread(this::checkLan, "alice-lan").start();
    }

    @Override
    protected void onStop() {
        // Left for another app. A screen that is only off keeps the call: waking the phone shows it again.
        PowerManager pm = getSystemService(PowerManager.class);
        if (pm == null || pm.isInteractive()) overLockScreen(false);
        super.onStop();
    }

    @Override
    protected void onDestroy() {
        Updater.listener = null;
        if (speech != null) speech.destroy();
        if (mic != null) mic.stop();
        if (tts != null) tts.shutdown();
        Calls.ring(this, false);
        if (events != null) events.stop();
        if (web != null) web.destroy();
        super.onDestroy();
    }

    @Override
    protected void onActivityResult(int req, int res, Intent data) {
        super.onActivityResult(req, res, data);
        if (req != REQ_FILE || fileCb == null) return;
        Uri[] out = null;
        if (res == RESULT_OK && data != null) {
            if (data.getClipData() != null) {
                ArrayList<Uri> list = new ArrayList<>();
                for (int i = 0; i < data.getClipData().getItemCount(); i++) list.add(data.getClipData().getItemAt(i).getUri());
                out = list.toArray(new Uri[0]);
            } else if (data.getData() != null) {
                out = new Uri[]{data.getData()};
            }
        }
        fileCb.onReceiveValue(out);
        fileCb = null;
    }

    /** Android 14 on may keep full-screen calls from an app until the user allows them in its settings: offered once. */
    private void offerFullScreenCalls() {
        if (Build.VERSION.SDK_INT < 34 || Prefs.cloud(this) || Prefs.fullScreenOffered(this)) return;
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm == null || nm.canUseFullScreenIntent()) return;
        Prefs.setFullScreenOffered(this);
        Views.ask(this, getString(R.string.fsi_title), getString(R.string.fsi_text), R.string.fsi_open, () -> {
            try {
                startActivity(new Intent(Settings.ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT, Uri.parse("package:" + getPackageName())));
            } catch (Exception ignored) {
                // a phone without that settings page: the call still rings as a notification
            }
        }, null);
    }

    private void askNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQ_NOTIFY);
        }
    }

    @Override
    public void onRequestPermissionsResult(int req, String[] perms, int[] res) {
        super.onRequestPermissionsResult(req, perms, res);
        if (req == REQ_MIC && res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED) startListening(lastLang);
        else if (req == REQ_MIC) js("aliceVoice", "{\"type\":\"error\",\"text\":" + JSONObject.quote(getString(R.string.mic_denied)) + "}");
        if (req == REQ_LIVE_MIC) js("aliceMicPermission", res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED ? "true" : "false");
        if (req == REQ_NOTIFY) {
            EventService.start(this);
            if (res.length > 0 && res[0] != PackageManager.PERMISSION_GRANTED) explainNotifications();
        }
    }

    /** Without notifications ALICE can't say on the phone that she asks, calls or is done: said once, with the way to allow them. */
    private void explainNotifications() {
        if (isFinishing() || Prefs.notifyExplained(this)) return;
        Prefs.setNotifyExplained(this);
        Views.ask(this, getString(R.string.notify_title), getString(R.string.notify_text), R.string.fsi_open, () -> {
            try {
                startActivity(new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName()));
            } catch (Exception ignored) {
                // a phone without that settings page: the text says what is missing
            }
        }, null);
    }

    private void js(String fn, String json) {
        ui.post(() -> { if (web != null) web.evaluateJavascript("window." + fn + " && window." + fn + "(" + json + ")", null); });
    }

    /* ---------------------------------------------------------------- speech recognition */
    private String lastLang = "tr-TR";

    private void startListening(String lang) {
        lastLang = lang == null || lang.isEmpty() ? "tr-TR" : lang;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC);
            return;
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            js("aliceVoice", "{\"type\":\"error\",\"text\":" + JSONObject.quote(getString(R.string.speech_unavailable)) + "}");
            return;
        }
        if (speech != null) speech.destroy();
        speech = SpeechRecognizer.createSpeechRecognizer(this);
        speech.setRecognitionListener(new RecognitionListener() {
            @Override public void onReadyForSpeech(Bundle b) { }
            @Override public void onBeginningOfSpeech() { }
            @Override public void onRmsChanged(float rms) {
                float level = Math.max(0f, Math.min(1f, (rms + 2f) / 12f));
                js("aliceVoice", "{\"type\":\"level\",\"level\":" + level + "}");
            }
            @Override public void onBufferReceived(byte[] b) { }
            @Override public void onEndOfSpeech() { }
            @Override public void onError(int err) {
                String msg = err == SpeechRecognizer.ERROR_NO_MATCH || err == SpeechRecognizer.ERROR_SPEECH_TIMEOUT
                        ? getString(R.string.speech_no_match) : err == SpeechRecognizer.ERROR_NETWORK || err == SpeechRecognizer.ERROR_NETWORK_TIMEOUT
                        ? getString(R.string.speech_network) : getString(R.string.speech_error, String.valueOf(err));
                js("aliceVoice", "{\"type\":\"error\",\"text\":" + JSONObject.quote(msg) + "}");
                js("aliceVoice", "{\"type\":\"end\"}");
            }
            @Override public void onResults(Bundle b) {
                ArrayList<String> r = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                String text = r != null && !r.isEmpty() ? r.get(0) : "";
                js("aliceVoice", "{\"type\":\"final\",\"text\":" + JSONObject.quote(text) + "}");
                js("aliceVoice", "{\"type\":\"end\"}");
            }
            @Override public void onPartialResults(Bundle b) {
                ArrayList<String> r = b.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION);
                if (r != null && !r.isEmpty()) js("aliceVoice", "{\"type\":\"partial\",\"text\":" + JSONObject.quote(r.get(0)) + "}");
            }
            @Override public void onEvent(int t, Bundle b) { }
        });
        Intent i = new Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM);
        i.putExtra(RecognizerIntent.EXTRA_LANGUAGE, lastLang);
        i.putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true);
        i.putExtra(RecognizerIntent.EXTRA_SPEECH_INPUT_COMPLETE_SILENCE_LENGTH_MILLIS, 1800L);
        speech.startListening(i);
    }

    /* ---------------------------------------------------------------- the bridge open to the page */
    private class Bridge {
        @JavascriptInterface public void listen(String lang) { if (!bridgeAllowed()) return; ui.post(() -> startListening(lang)); }
        @JavascriptInterface public void stopListening() { ui.post(() -> { if (speech != null) speech.stopListening(); }); }
        @JavascriptInterface public void cancelListening() { ui.post(() -> { if (speech != null) speech.cancel(); }); }
        /** Live call microphone: chunks arrive through window.aliceMic({pcm, lv}). Without permission, false (permission is asked). */
        @JavascriptInterface public boolean micStart() {
            if (!bridgeAllowed()) return false;
            if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                ui.post(() -> requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_LIVE_MIC));
                return false;
            }
            if (mic == null) mic = new NativeMic(MainActivity.this);
            return mic.start((b64, peak) -> js("aliceMic", "{\"pcm\":\"" + b64 + "\",\"lv\":" + peak + "}"));
        }
        @JavascriptInterface public void micStop() { if (mic != null) mic.stop(); }

        @JavascriptInterface public void vibrate(int ms) {
            if (!bridgeAllowed()) return;
            Vibrator v = getSystemService(Vibrator.class);
            if (v != null && v.hasVibrator()) v.vibrate(VibrationEffect.createOneShot(Math.max(5, Math.min(ms, 400)), VibrationEffect.DEFAULT_AMPLITUDE));
        }

        @JavascriptInterface public void notify(String title, String body, String tag) {
            if (!bridgeAllowed()) return;
            EventService.notifyAlert(MainActivity.this, title, body, tag, "bell", null);
        }

        @JavascriptInterface public void ring(boolean on) { if (bridgeAllowed()) Calls.ring(MainActivity.this, on); }
        @JavascriptInterface public void speak(String text) { if (!bridgeAllowed()) return; ui.post(() -> speakNow(text)); }
        /** The language the next sentences are in ("tr-TR"): what ALICE speaks, not what the phone is set to. */
        @JavascriptInterface public void voiceLanguage(String tag) {
            if (!bridgeAllowed() || tag == null || tag.isEmpty()) return;
            ui.post(() -> {
                if (tag.equals(speechTag)) return;
                speechTag = tag;
                if (ttsReady && tts != null) tts.setLanguage(Locale.forLanguageTag(tag));
            });
        }
        @JavascriptInterface public void stopSpeaking() { ui.post(() -> { if (tts != null) tts.stop(); }); }
        @JavascriptInterface public void keepScreen(boolean on) {
            if (!bridgeAllowed()) return;
            ui.post(() -> {
                if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                else {
                    getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                    overLockScreen(false);
                }
            });
        }

        @JavascriptInterface public void setBadge(int n) { /* the launcher badge comes from the notification count */ }

        @JavascriptInterface public void reconfigure() {
            if (!bridgeAllowed()) return;
            ui.post(() -> {
                Intent i = new Intent(MainActivity.this, SetupActivity.class);
                i.putExtra("change", true);
                startActivity(i);
            });
        }

        /** The phone's ALICE account: the cloud, the computers, letting devices in (AccountActivity). */
        @JavascriptInterface public void account() {
            if (!bridgeAllowed()) return;
            ui.post(() -> startActivity(new Intent(MainActivity.this, AccountActivity.class)));
        }

        // A file ALICE sent (send_file, #1206): the page fetched it and hands its bytes over; "" = done, else why not.
        @JavascriptInterface public String saveFile(String name, String mime, String base64) {
            if (!bridgeAllowed()) return "not allowed";
            return SharedFiles.save(MainActivity.this, name, mime, base64);
        }
        @JavascriptInterface public String openFile(String name, String mime, String base64) {
            if (!bridgeAllowed()) return "not allowed";
            return SharedFiles.open(MainActivity.this, name, mime, base64);
        }

        @JavascriptInterface public String version() { return BuildConfigVersion.name(MainActivity.this); }
        @JavascriptInterface public long versionCode() { return Updater.versionCode(MainActivity.this); }
        @JavascriptInterface public void checkUpdate() { if (bridgeAllowed()) Updater.check(MainActivity.this, true); }
        /** The app's update from GitHub Releases (#1214): current → latest, size, notes, progress, the one error. */
        @JavascriptInterface public String updateState() { return Updater.stateJson(MainActivity.this); }
        @JavascriptInterface public String updateLog() { return Updater.logTail(MainActivity.this); }

        @JavascriptInterface public String network() {
            ConnectivityManager cm = getSystemService(ConnectivityManager.class);
            NetworkCapabilities nc = cm == null ? null : cm.getNetworkCapabilities(cm.getActiveNetwork());
            if (nc == null) return MainActivity.this.getString(R.string.net_none);
            if (nc.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) return "VPN";
            if (nc.hasTransport(NetworkCapabilities.TRANSPORT_WIFI)) return "Wi-Fi";
            if (nc.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR)) return MainActivity.this.getString(R.string.net_mobile);
            return MainActivity.this.getString(R.string.net_connected);
        }

        @JavascriptInterface public void setTheme(String t) {
            ui.post(() -> {
                boolean nightSys = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK) == Configuration.UI_MODE_NIGHT_YES;
                boolean dark = "dark".equals(t) || (!"light".equals(t) && nightSys);
                Window w = getWindow();
                int bg = dark ? Color.parseColor("#191919") : Color.parseColor("#FAFAFA");
                w.setStatusBarColor(bg);
                w.setNavigationBarColor(bg);
                if (web != null) web.setBackgroundColor(bg);
                View d = w.getDecorView();
                int f = d.getSystemUiVisibility();
                f = dark ? f & ~View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR & ~View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR
                         : f | View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
                d.setSystemUiVisibility(f);
            });
        }

        // From the offline page: retry.
        @JavascriptInterface public void retry() {
            if (!bridgeAllowed()) return;
            ui.post(() -> open(null));
        }

        // From the offline page, when the WebView is too old for ALICE's pages.
        @JavascriptInterface public void updateWebView() {
            if (!bridgeAllowed()) return;
            ui.post(() -> WebViewAge.update(MainActivity.this));
        }
    }

    /** The version name (without depending on BuildConfig). */
    static final class BuildConfigVersion {
        static String name(Context c) {
            try { return c.getPackageManager().getPackageInfo(c.getPackageName(), 0).versionName; } catch (Exception e) { return "?"; }
        }
    }
}
