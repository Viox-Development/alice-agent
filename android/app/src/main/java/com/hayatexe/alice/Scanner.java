package com.hayatexe.alice;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;

import com.google.zxing.client.android.Intents;
import com.journeyapps.barcodescanner.ScanOptions;

import java.util.function.Consumer;

/** The QR code scanner of a screen. The camera permission is asked here, before the scanner opens: a scanner opened without
 *  it crashed on some phones. */
final class Scanner {
    static final int REQ_SCAN = 21;
    static final int REQ_CAMERA = 22;
    private final Activity a;
    private final Consumer<String> found;
    private final Consumer<String> failed;
    private int prompt = R.string.scan_prompt_pc;

    Scanner(Activity a, Consumer<String> found, Consumer<String> failed) {
        this.a = a;
        this.found = found;
        this.failed = failed;
    }

    /** prompt: what to point the camera at, on two lines. */
    void scan(int prompt) {
        this.prompt = prompt;
        if (a.checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            a.requestPermissions(new String[]{Manifest.permission.CAMERA}, REQ_CAMERA);
            return;
        }
        try {
            ScanOptions o = new ScanOptions();
            o.setDesiredBarcodeFormats(ScanOptions.QR_CODE);
            o.setPrompt(a.getString(prompt));
            o.setBeepEnabled(false);
            o.setOrientationLocked(false);
            a.startActivityForResult(o.createScanIntent(a), REQ_SCAN);
        } catch (RuntimeException e) {
            failed.accept(a.getString(R.string.setup_scan_failed, e.getClass().getSimpleName()));
        }
    }

    void onPermission(int req, int[] results) {
        if (req != REQ_CAMERA) return;
        if (results.length > 0 && results[0] == PackageManager.PERMISSION_GRANTED) scan(prompt);
        else failed.accept(a.getString(R.string.setup_no_camera));
    }

    void onResult(int req, int res, Intent data) {
        if (req != REQ_SCAN || res != Activity.RESULT_OK || data == null) return;
        String text = data.getStringExtra(Intents.Scan.RESULT);
        if (text != null) found.accept(text);
    }
}
