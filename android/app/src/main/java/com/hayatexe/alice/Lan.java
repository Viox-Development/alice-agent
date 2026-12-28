package com.hayatexe.alice;

import android.content.Context;
import android.net.ConnectivityManager;
import android.net.Network;
import android.os.SystemClock;
import android.util.Log;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * Whether the PC's address on the home network is the PC now, and what may be sent there (LanProof). An answer counts for
 * the network the phone is in and for a minute; on another network the phone asks again before it sends anything.
 */
final class Lan {
    private static final String TAG = "AliceLan";
    private static final long FRESH_MS = 60_000;
    /** The PC's own page can't ask for a new pass, so it gets one for a day (Prefs.appUrl). */
    private static final long PAGE_SECONDS = 24 * 3600;

    /** The address is there, but nothing may be sent to it; why is OLD or OTHER, or NONE when nobody answered. */
    static final class NotProved extends IOException {
        final LanProof.Answer why;

        NotProved(LanProof.Answer why) {
            super("not proved: " + why);
            this.why = why;
        }
    }

    private static final class Known {
        final String where;
        final long at, until;
        final LanProof.Answer answer;

        Known(String where, long at, long until, LanProof.Answer answer) {
            this.where = where;
            this.at = at;
            this.until = until;
            this.answer = answer;
        }
    }

    private static Known known;
    /** Where the user said that an ALICE from before the proof is theirs: that PC, on that network, while the app runs. */
    private static volatile String trusted = "";

    private Lan() {}

    /** The paired PC and the network the phone is in, as one text. */
    static String where(Context c) {
        ConnectivityManager cm = c.getSystemService(ConnectivityManager.class);
        Network n = cm == null ? null : cm.getActiveNetwork();
        return (n == null ? 0 : n.getNetworkHandle()) + " " + Prefs.lan(c) + " " + Prefs.token(c);
    }

    static void trust(Context c) { trusted = where(c); }

    static boolean trusts(Context c) { return trusted.equals(where(c)); }

    /** Ask the PC's address who it is, unless it said so within the last minute. Makes a network request: never on the main
     *  thread. */
    static LanProof.Answer ask(Context c) { return look(c).answer; }

    /** May the phone send something that opens ALICE to the PC's address now? */
    static boolean allowed(Context c, LanProof.Answer a) {
        return a == LanProof.Answer.PROVED || (a == LanProof.Answer.OLD && trusts(c));
    }

    private static synchronized Known look(Context c) {
        String where = where(c);
        long now = SystemClock.elapsedRealtime();
        // Nobody there: requests that come together don't each wait for the same silence.
        long keep = known != null && known.answer == LanProof.Answer.NONE ? 2000 : FRESH_MS;
        if (known != null && known.where.equals(where) && now - known.at < keep
                && (known.answer == LanProof.Answer.NONE || allowed(c, known.answer))) return known;
        known = request(c, where);
        return known;
    }

    private static Known request(Context c, String where) {
        String base = Prefs.lan(c), key = Prefs.token(c), address = LanProof.address(base), nonce = LanProof.nonce();
        if (address.isEmpty() || key.isEmpty()) return new Known(where, 0, 0, LanProof.Answer.NONE);
        long asked = SystemClock.elapsedRealtime();
        HttpURLConnection h = null;
        try {
            h = (HttpURLConnection) new URL(base + LanProof.PATH + "?n=" + nonce).openConnection();
            h.setInstanceFollowRedirects(false);
            h.setUseCaches(false);
            h.setConnectTimeout(1500);
            h.setReadTimeout(3000);
            int status = h.getResponseCode();
            String body = status == 200 ? text(h.getInputStream()) : "";
            LanProof.Answer a = LanProof.read(status, h.getHeaderField("Server"), body, key, address, nonce, Prefs.proved(c));
            if (a == LanProof.Answer.PROVED) Prefs.setProved(c);
            else Log.i(TAG, "the PC's address answered " + status + ": " + a);
            return new Known(where, asked, a == LanProof.Answer.PROVED ? LanProof.until(body) : 0, a);
        } catch (IOException | RuntimeException e) {
            return new Known(where, SystemClock.elapsedRealtime(), 0, LanProof.Answer.NONE);
        } finally {
            if (h != null) h.disconnect();
        }
    }

    private static String text(InputStream in) throws IOException {
        try (InputStream is = in) {
            ByteArrayOutputStream b = new ByteArrayOutputStream();
            byte[] buf = new byte[1024];
            int n;
            while (b.size() < 4096 && (n = is.read(buf)) > 0) b.write(buf, 0, n);
            return new String(b.toByteArray(), StandardCharsets.UTF_8);
        }
    }

    /** What to send to the PC's address in the key's place, or NotProved. */
    static String pass(Context c) throws NotProved { return pass(c, 0); }

    static String pagePass(Context c) throws NotProved { return pass(c, PAGE_SECONDS); }

    private static String pass(Context c, long longer) throws NotProved {
        Known k = look(c);
        if (!allowed(c, k.answer)) throw new NotProved(k.answer);
        if (k.answer == LanProof.Answer.OLD) return Prefs.token(c);  // the user's yes; it knows nothing but the key
        return LanProof.pass(Prefs.token(c), LanProof.address(Prefs.lan(c)), k.until + longer);
    }
}
