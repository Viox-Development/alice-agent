package com.hayatexe.alice;

import android.content.Context;
import android.content.SharedPreferences;
import android.os.Build;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;

import com.hayatexe.alice.account.AccountClient;
import com.hayatexe.alice.account.AccountCrypto;
import com.hayatexe.alice.account.AccountError;
import com.hayatexe.alice.account.Tunnel;

import org.json.JSONException;
import org.json.JSONObject;

import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.util.Arrays;
import java.util.Base64;

import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/**
 * The phone's ALICE account (#1054, #1126): its device keys, its session and the tunnel to the chosen PC.
 *
 * The device keys never leave the phone. They are kept in the app's private storage wrapped with an AES key that
 * lives in the Android Keystore and can't be exported, so a copy of the app's files (a backup, a rooted read) is
 * useless without this phone. If the wrapped keys can't be opened (restored to another phone), the account is
 * forgotten here and the phone signs in again as a new device, which the PC has to approve.
 *
 * Away from home the app reaches the PC through the account server: every request is signed by this phone and
 * end-to-end encrypted to the PC, which answers the same way. The page's requests use the made-up address
 * {@link #ORIGIN}; MainActivity hands those to {@link TunnelWeb} instead of the network.
 */
final class AccountHome {
    /** Where the page lives while it goes through the account. ".invalid" can never be a real site. */
    static final String ORIGIN = "https://pc.alice.invalid";
    static final String HOST = "pc.alice.invalid";
    /** The chosen "computer" when the phone chats with the account server's cloud instead (CloudWeb). */
    static final String CLOUD = "cloud";
    static final String CLOUD_HOST = CloudWeb.HOST;
    static final String CLOUD_ORIGIN = "https://" + CLOUD_HOST;

    private static final String PREFS = "alice_account";
    private static final String KEY_ALIAS = "alice-account-device-keys";
    private static final int GCM_TAG_BITS = 128;
    /** One saved session per server, "session " + its address: signed out, it still holds the server's keys, the account's
     *  device list and vault keys as this phone last saw them, so nobody can slip others in at the next sign-in. */
    private static final String SESSION = "session ";

    private static AccountClient client;
    private static Tunnel tunnel;

    private AccountHome() {}

    private static SharedPreferences sp(Context c) {
        return c.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static String server(Context c) { return AccountClient.today(sp(c).getString("server", "")); }

    static String pc(Context c) { return sp(c).getString("pc", ""); }

    /** Signed in to the account and set to chat with its cloud: it works with every PC off. */
    static boolean cloud(Context c) { return CLOUD.equals(pc(c)); }

    /** Signed in, approved by the account and a PC chosen: the account is a way to the PC. */
    static boolean ready(Context c) {
        return !pc(c).isEmpty() && signedIn(c);
    }

    /** The account client for the saved server, made once. */
    static synchronized AccountClient client(Context c) throws AccountError {
        String url = server(c);
        if (url.isEmpty()) throw new AccountError("No ALICE account on this phone.");
        if (client != null && client.url.equals(AccountCrypto.checkUrl(url))) return client;
        tunnel = null;
        url = AccountCrypto.checkUrl(url);
        String old = sp(c).getString("session", "");  // from before each server had its own
        if (!old.isEmpty()) {
            SharedPreferences.Editor e = sp(c).edit().remove("session");
            try {
                e.putString(SESSION + new JSONObject(old).getString("url"), old);
            } catch (JSONException ignored) {
                // damaged: nothing to keep
            }
            e.apply();
        }
        for (String was : AccountClient.FORMER_SERVERS) {  // the server moved: what the phone knows of it goes along
            String kept = sp(c).getString(SESSION + was, "");
            if (kept.isEmpty() || !AccountClient.today(was).equals(url)) continue;
            SharedPreferences.Editor e = sp(c).edit().remove(SESSION + was);
            if (sp(c).getString(SESSION + url, "").isEmpty()) e.putString(SESSION + url, kept);
            e.putString("server", url).apply();
        }
        client = new AccountClient(url, keys(c), "phone", deviceName(), new PrefsStore(c, url), null);
        return client;
    }

    /** The account client for a server being signed in to, with this phone's keys. What the phone knows of another server
     *  (its keys, the account's device list) stays kept with that one. */
    static synchronized AccountClient start(Context c, String url) throws AccountError {
        String checked = AccountClient.typed(url);
        if (!checked.equals(server(c))) {
            sp(c).edit().putString("server", checked).remove("pc").apply();
            client = null;
            tunnel = null;
        }
        return client(c);
    }

    static synchronized void choosePc(Context c, String id) {
        sp(c).edit().putString("pc", id).apply();
        tunnel = null;
    }

    /** Signed in and let in by the account, whatever the phone chats with. */
    static boolean signedIn(Context c) {
        if (server(c).isEmpty()) return false;
        try {
            AccountClient a = client(c);
            return a.signedIn() && "approved".equals(a.state());
        } catch (AccountError e) {
            return false;
        }
    }

    static String deviceId(Context c) throws IllegalStateException {
        try {
            return client(c).keys.deviceId;
        } catch (AccountError e) {
            throw new IllegalStateException(e.getMessage());
        }
    }

    /** The sign-in under way in the browser, kept because Android may close the app meanwhile: its id, page and mode.
     *  None of it signs anybody in: finishing needs the page's code and this phone's key. */
    static String link(Context c) { return sp(c).getString("link", ""); }
    static String linkUrl(Context c) { return sp(c).getString("link_url", ""); }
    static String linkMode(Context c) { return sp(c).getString("link_mode", ""); }
    static void setLink(Context c, String id, String url, String mode) {
        if (id.isEmpty()) sp(c).edit().remove("link").remove("link_url").remove("link_mode").apply();
        else sp(c).edit().putString("link", id).putString("link_url", url).putString("link_mode", mode).apply();
    }

    /** A recovery code was made and nobody said yet that they wrote it down. */
    static boolean recoveryUnseen(Context c) { return sp(c).getBoolean("recovery_unseen", false); }
    static void setRecoveryUnseen(Context c, boolean on) {
        if (on) sp(c).edit().putBoolean("recovery_unseen", true).apply();
        else sp(c).edit().remove("recovery_unseen").apply();
    }

    /** The user said "later" to adding a mail address to an account that has none: asked once, not every time. */
    static boolean mailLater(Context c) { return sp(c).getBoolean("mail_later", false); }
    static void setMailLater(Context c) { sp(c).edit().putBoolean("mail_later", true).apply(); }

    static void chooseCloud(Context c) { choosePc(c, CLOUD); }

    /** The one tunnel to the chosen PC. The server hands each envelope out once, so the page, notifications and
     *  "Allow" buttons share this one poller. */
    static synchronized Tunnel tunnel(Context c) throws AccountError {
        String pc = pc(c);
        if (pc.isEmpty()) throw new AccountError("No computer chosen for the ALICE account.");
        if (CLOUD.equals(pc)) throw new AccountError("The ALICE account is set to the cloud, not to a computer.");
        AccountClient a = client(c);
        if (tunnel == null || tunnel.client != a || !tunnel.pc.equals(pc)) tunnel = new Tunnel(a, pc);
        return tunnel;
    }

    /** Sign out on the server and forget the account here, with the chats the phone kept (PhoneUi.forgetPageData).
     *  The device keys stay, and what the phone knows of the server and the account (SESSION): signing in again reuses them. */
    static void signOut(Context c) {
        AccountClient a;
        synchronized (AccountHome.class) {
            a = client;
        }
        if (a != null) a.signOut();
        synchronized (AccountHome.class) {
            sp(c).edit().remove("server").remove("pc").remove("session").remove("link").remove("link_url").remove("link_mode")
                    .remove("recovery_unseen").remove("mail_later").apply();
            client = null;
            tunnel = null;
        }
        PhoneUi.forgetPageData();
        EventService.cancelAlerts(c);
    }

    /** This phone was removed from the account, and its old keys never work again: make new ones. It signs in as a new
     *  device, which another one has to let in. */
    static synchronized void newKeys(Context c) {
        sp(c).edit().remove("keys").apply();
        client = null;
        tunnel = null;
    }

    static String deviceName() {
        String m = Build.MODEL == null ? "" : Build.MODEL.trim();
        String maker = Build.MANUFACTURER == null ? "" : Build.MANUFACTURER.trim();
        if (!maker.isEmpty() && !m.toLowerCase().startsWith(maker.toLowerCase())) m = maker + " " + m;
        return m.isEmpty() ? "Android phone" : m;
    }

    /* ---------------------------------------------------------------- the session between runs */
    private static final class PrefsStore implements AccountClient.Store {
        private final Context c;
        private final String name;

        PrefsStore(Context c, String url) {
            this.c = c.getApplicationContext();
            this.name = SESSION + url;
        }

        @Override
        public JSONObject load() {
            String s = sp(c).getString(name, "");
            if (s.isEmpty()) return null;
            try {
                return new JSONObject(s);
            } catch (JSONException e) {
                return null;
            }
        }

        @Override
        public void save(JSONObject session) {
            // The tokens in it are already sealed to this phone's own key (AccountClient).
            sp(c).edit().putString(name, session.toString()).apply();
        }
    }

    /* ---------------------------------------------------------------- device keys, wrapped by the Keystore */
    private static AccountCrypto.DeviceKeys keys(Context c) throws AccountError {
        String wrapped = sp(c).getString("keys", "");
        if (!wrapped.isEmpty()) {
            byte[] raw = null;
            try {
                raw = unwrap(Base64.getDecoder().decode(wrapped));
                return AccountCrypto.DeviceKeys.fromBytes(raw);
            } catch (GeneralSecurityException | IllegalArgumentException | AccountError e) {
                // Restored from another phone, or the Keystore key is gone: start over as a new device.
                sp(c).edit().remove("keys").remove("pc").apply();
            } finally {
                if (raw != null) Arrays.fill(raw, (byte) 0);
            }
        }
        AccountCrypto.DeviceKeys fresh = AccountCrypto.DeviceKeys.generate();
        byte[] raw = fresh.toBytes();
        try {
            sp(c).edit().putString("keys", Base64.getEncoder().encodeToString(wrap(raw))).apply();
        } catch (GeneralSecurityException e) {
            throw new AccountError("This phone couldn't keep the account keys safe (" + e.getClass().getSimpleName() + ").");
        } finally {
            Arrays.fill(raw, (byte) 0);
        }
        return fresh;
    }

    private static SecretKey wrappingKey() throws GeneralSecurityException {
        KeyStore ks = KeyStore.getInstance("AndroidKeyStore");
        try {
            ks.load(null);
        } catch (java.io.IOException e) {
            throw new GeneralSecurityException(e);
        }
        KeyStore.Entry e = ks.getEntry(KEY_ALIAS, null);
        if (e instanceof KeyStore.SecretKeyEntry) return ((KeyStore.SecretKeyEntry) e).getSecretKey();
        KeyGenerator g = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        g.init(new KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .build());
        return g.generateKey();
    }

    /** [12-byte IV][AES-GCM ciphertext]; the Keystore picks the IV. */
    private static byte[] wrap(byte[] raw) throws GeneralSecurityException {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, wrappingKey());
        cipher.updateAAD(KEY_ALIAS.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        byte[] iv = cipher.getIV();
        byte[] ct = cipher.doFinal(raw);
        byte[] out = new byte[1 + iv.length + ct.length];
        out[0] = (byte) iv.length;
        System.arraycopy(iv, 0, out, 1, iv.length);
        System.arraycopy(ct, 0, out, 1 + iv.length, ct.length);
        return out;
    }

    private static byte[] unwrap(byte[] data) throws GeneralSecurityException {
        if (data.length < 2 || data[0] < 12 || data[0] > 16 || data.length < 1 + data[0] + 16) {
            throw new GeneralSecurityException("bad wrapped keys");
        }
        int ivLen = data[0];
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, wrappingKey(), new GCMParameterSpec(GCM_TAG_BITS, data, 1, ivLen));
        cipher.updateAAD(KEY_ALIAS.getBytes(java.nio.charset.StandardCharsets.UTF_8));
        return cipher.doFinal(data, 1 + ivLen, data.length - 1 - ivLen);
    }
}
