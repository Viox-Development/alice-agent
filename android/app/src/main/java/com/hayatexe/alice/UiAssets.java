package com.hayatexe.alice;

import java.util.Locale;

/**
 * The bundled phone UI's files (#1214): which asset an address of https://appassets.androidplatform.net names, and its
 * type. Free of Android classes, so it runs as a plain JUnit test (UiAssetsTest); PhoneUi does the WebView side.
 */
final class UiAssets {
    /** The folder the build puts the bundle in (android/app/build.gradle, task bundlePhoneUi). */
    static final String ROOT = "phone-ui/";

    private UiAssets() {}

    /** The asset for a path under one of the served folders ("ui/" or "static/"), or null when it can't be one. */
    static String asset(String folder, String path) {
        if (path == null || path.isEmpty() || path.length() > 200) return null;
        if (path.startsWith("/") || path.contains("\\") || path.contains("..") || path.contains("//")) return null;
        if (!path.matches("[A-Za-z0-9_./\\-]+")) return null;
        return ROOT + folder + path;
    }

    /** The type the page needs for a file: scripts and styles must say what they are, or the page refuses them. */
    static String mime(String name) {
        String n = name.toLowerCase(Locale.ROOT);
        int dot = n.lastIndexOf('.');
        String ext = dot < 0 ? "" : n.substring(dot + 1);
        switch (ext) {
            case "html": return "text/html";
            case "js": return "text/javascript";
            case "css": return "text/css";
            case "json": return "application/json";
            case "png": return "image/png";
            case "webp": return "image/webp";
            case "svg": return "image/svg+xml";
            case "ico": return "image/x-icon";
            case "woff2": return "font/woff2";
            case "txt": return "text/plain";
            case "md": return "text/markdown";
            default: return "application/octet-stream";
        }
    }

    static boolean text(String mime) {
        return mime.startsWith("text/") || mime.equals("application/json") || mime.equals("image/svg+xml");
    }
}
