package com.hayatexe.alice;

import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.net.Uri;

import androidx.webkit.WebViewCompat;

/** Is the phone's Android System WebView new enough for ALICE's pages? With an older one they stayed blank (#1837). */
final class WebViewAge {
    /** The pages' scripts use private methods (84) and their styles inset (87) and aspect-ratio (88). */
    static final int OLDEST = 88;
    private static final String GOOGLES = "com.google.android.webview";

    private WebViewAge() {}

    /** 113 for "113.0.5672.136"; 0 when it can't be read. */
    static int major(String version) {
        if (version == null) return 0;
        int end = 0;
        while (end < version.length() && end < 6 && Character.isDigit(version.charAt(end))) end++;
        return end == 0 ? 0 : Integer.parseInt(version.substring(0, end));
    }

    /** A version that can't be read is not too old: the page is tried as before. */
    static boolean tooOld(String version) {
        int m = major(version);
        return m > 0 && m < OLDEST;
    }

    static boolean tooOld(Context c) {
        PackageInfo p = WebViewCompat.getCurrentWebViewPackage(c);
        return p != null && tooOld(p.versionName);
    }

    /** The store page of the WebView this phone uses (on some phones that is Chrome). */
    static void update(Context c) {
        PackageInfo p = WebViewCompat.getCurrentWebViewPackage(c);
        String name = p == null || p.packageName.equals("com.android.webview") ? GOOGLES : p.packageName;
        for (String at : new String[]{"market://details?id=", "https://play.google.com/store/apps/details?id="}) {
            try {
                c.startActivity(new Intent(Intent.ACTION_VIEW, Uri.parse(at + name)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                return;
            } catch (RuntimeException e) {
                // no store on this phone: the browser then
            }
        }
    }
}
