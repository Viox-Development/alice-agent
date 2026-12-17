package com.hayatexe.alice;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.ContentResolver;
import android.content.ContentValues;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.provider.MediaStore;

import androidx.core.content.FileProvider;

import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.util.Base64;
import java.util.Locale;

/**
 * Files ALICE sent with send_file, saved or opened on the phone (#1206). The WebView has no downloads, no new windows
 * and no share sheet, so the page fetches the file itself (over the LAN, the relay or the account tunnel alike) and
 * hands its bytes here: {@link #save} puts them in the phone's Downloads, {@link #open} gives them to the app that
 * opens their type (a picture viewer, the browser for HTML, a PDF reader).
 *
 * Both return "" when it worked, otherwise the reason, which the page shows in a toast: never silent.
 */
final class SharedFiles {
    static final int MAX_BYTES = 32 * 1024 * 1024;
    static final int REQ_STORAGE = 15;
    private static final String DIR = "shared";
    private static final long KEEP_MS = 24L * 3600 * 1000;

    private SharedFiles() { }

    /** A file name safe to create: no folders, no control or reserved characters, not empty, not too long. */
    static String safeName(String name) {
        String n = name == null ? "" : name;
        int slash = Math.max(n.lastIndexOf('/'), n.lastIndexOf('\\'));
        if (slash >= 0) n = n.substring(slash + 1);
        n = n.replaceAll("[\\x00-\\x1f<>:\"|?*]+", "_").trim();
        while (n.startsWith(".")) n = n.substring(1);
        if (n.isEmpty()) n = "file";
        if (n.length() > 120) {
            int dot = n.lastIndexOf('.');
            String ext = dot > 0 && n.length() - dot <= 10 ? n.substring(dot) : "";
            n = n.substring(0, 120 - ext.length()) + ext;
        }
        return n;
    }

    /** "text/html; charset=utf-8" → "text/html"; empty → a type from the name's extension. */
    static String plainMime(String mime, String name) {
        String m = mime == null ? "" : mime;
        int semi = m.indexOf(';');
        if (semi >= 0) m = m.substring(0, semi);
        m = m.trim().toLowerCase(Locale.ROOT);
        if (!m.isEmpty() && !m.equals("application/octet-stream")) return m;
        String n = name == null ? "" : name.toLowerCase(Locale.ROOT);
        int dot = n.lastIndexOf('.');
        String ext = dot >= 0 ? n.substring(dot + 1) : "";
        switch (ext) {
            case "html": case "htm": return "text/html";
            case "pdf": return "application/pdf";
            case "png": return "image/png";
            case "jpg": case "jpeg": return "image/jpeg";
            case "gif": return "image/gif";
            case "webp": return "image/webp";
            case "svg": return "image/svg+xml";
            case "txt": case "log": return "text/plain";
            case "md": return "text/markdown";
            case "csv": return "text/csv";
            case "json": return "application/json";
            case "zip": return "application/zip";
            case "mp3": return "audio/mpeg";
            case "mp4": return "video/mp4";
            default: return "application/octet-stream";
        }
    }

    static byte[] decode(String base64) {
        if (base64 == null) throw new IllegalArgumentException("no data");
        // strict: a garbled payload is an error, not a quietly shorter file (readAsDataURL has no line breaks)
        byte[] b = Base64.getDecoder().decode(base64.trim());
        if (b.length == 0 && !base64.trim().isEmpty()) throw new IllegalArgumentException("garbled");
        if (b.length > MAX_BYTES) throw new IllegalArgumentException("too big");
        return b;
    }

    static String save(Activity a, String name, String mime, String base64) {
        String safe = safeName(name);
        String type = plainMime(mime, safe);
        byte[] data;
        try {
            data = decode(base64);
        } catch (IllegalArgumentException e) {
            return a.getString(R.string.file_bad);
        } catch (OutOfMemoryError e) {
            return a.getString(R.string.file_save_failed);
        }
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                ContentResolver r = a.getContentResolver();
                ContentValues v = new ContentValues();
                v.put(MediaStore.MediaColumns.DISPLAY_NAME, safe);
                v.put(MediaStore.MediaColumns.MIME_TYPE, type);
                v.put(MediaStore.MediaColumns.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS);
                v.put(MediaStore.MediaColumns.IS_PENDING, 1);
                Uri u = r.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, v);
                if (u == null) return a.getString(R.string.file_save_failed);
                try (OutputStream o = r.openOutputStream(u)) {
                    if (o == null) throw new IOException("no stream");
                    o.write(data);
                } catch (IOException e) {
                    r.delete(u, null, null);
                    throw e;
                }
                v.clear();
                v.put(MediaStore.MediaColumns.IS_PENDING, 0);
                r.update(u, v, null, null);
                return "";
            }
            // Android 8 and 9: the public Downloads folder, with the storage permission
            if (a.checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED) {
                a.runOnUiThread(() -> a.requestPermissions(new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE}, REQ_STORAGE));
                return a.getString(R.string.file_need_storage);
            }
            File dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
            if (!dir.isDirectory() && !dir.mkdirs()) return a.getString(R.string.file_save_failed);
            File f = unique(dir, safe);
            try (FileOutputStream o = new FileOutputStream(f)) {
                o.write(data);
            }
            return "";
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            return a.getString(R.string.file_save_failed);
        }
    }

    static String open(Activity a, String name, String mime, String base64) {
        String safe = safeName(name);
        String type = plainMime(mime, safe);
        byte[] data;
        try {
            data = decode(base64);
        } catch (IllegalArgumentException e) {
            return a.getString(R.string.file_bad);
        } catch (OutOfMemoryError e) {
            return a.getString(R.string.file_open_failed);
        }
        try {
            File dir = new File(a.getCacheDir(), DIR);
            if (!dir.isDirectory() && !dir.mkdirs()) return a.getString(R.string.file_open_failed);
            sweep(dir);
            File f = new File(dir, safe);
            try (FileOutputStream o = new FileOutputStream(f)) {
                o.write(data);
            }
            Uri u = FileProvider.getUriForFile(a, a.getPackageName() + ".files", f);
            Intent i = new Intent(Intent.ACTION_VIEW);
            i.setDataAndType(u, type);
            i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            a.startActivity(Intent.createChooser(i, safe).addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
            return "";
        } catch (ActivityNotFoundException e) {
            return a.getString(R.string.file_no_app);
        } catch (IOException | RuntimeException | OutOfMemoryError e) {
            return a.getString(R.string.file_open_failed);
        }
    }

    /** Files opened earlier are only needed while their viewer reads them. */
    private static void sweep(File dir) {
        File[] old = dir.listFiles();
        if (old == null) return;
        long now = System.currentTimeMillis();
        for (File f : old) if (now - f.lastModified() > KEEP_MS) //noinspection ResultOfMethodCallIgnored
            f.delete();
    }

    private static File unique(File dir, String name) {
        File f = new File(dir, name);
        if (!f.exists()) return f;
        int dot = name.lastIndexOf('.');
        String base = dot > 0 ? name.substring(0, dot) : name, ext = dot > 0 ? name.substring(dot) : "";
        for (int n = 1; n < 1000; n++) {
            f = new File(dir, base + " (" + n + ")" + ext);
            if (!f.exists()) return f;
        }
        return new File(dir, base + " " + System.currentTimeMillis() + ext);
    }
}
