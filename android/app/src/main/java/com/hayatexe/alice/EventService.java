package com.hayatexe.alice;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.SystemClock;
import android.service.notification.StatusBarNotification;

import org.json.JSONArray;
import org.json.JSONObject;

import com.hayatexe.alice.account.AccountClient;
import com.hayatexe.alice.account.AccountError;
import com.hayatexe.alice.account.Tunnel;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;
import java.util.Set;

/**
 * Listens to ALICE even while the app is closed and shows the important things as notifications:
 *  - when ALICE asks for permission (running a command, sending a message): "Allow" and "Deny" in the notification
 *  - when ALICE asks a question (a multiple-choice question, a question from an agent in a project)
 *  - important alerts on the computer (the GPU got hot, the disk is full...): from the core's event log
 *  - when ALICE finished a reply or a background task while you were away from the computer (#1018)
 * It stays connected to the computer's event stream (/api/events); if that drops, it retries at growing intervals.
 * Set to the ALICE cloud (CloudWeb) it stays on the cloud's signed event stream instead and tells you when a cloud reply
 * is done, or a cloud turn failed, while the app isn't in front; the cloud has no permissions, projects or calls to
 * hear about.
 */
public class EventService extends Service {
    static final String CH_STATUS = "status", CH_ASK = "ask", CH_ALERT = "alert";
    private static final String STREAM = "/api/events?every=40";
    static final int ID_STATUS = 1, ID_ALERT_GROUP = 2;
    private static final String GROUP = "alice.alerts";

    private volatile boolean running;
    private Thread sse, poll;
    // A cloud turn's reply as it stands, by chat: stream_end comes after every model step that wrote text, also the
    // steps between tool calls, so the reply is notified once, at turn_done (#1284). A chat whose turn failed is in
    // failed: its error took the notification's place.
    private final Map<String, String> cloudReply = new HashMap<>();
    private final Set<String> cloudFailed = new HashSet<>();
    private static final Set<String> told = java.util.Collections.synchronizedSet(new HashSet<>());  // questions already in the shade
    private static final Object NAP = new Object();  // both loops rest on it: nudge() ends the rest
    private static volatile EventService now;
    private volatile long heard;  // when the stream last said something (elapsedRealtime)
    private volatile Runnable cut;  // closes the stream that is open
    private final Set<String> seenReminders = java.util.Collections.synchronizedSet(new HashSet<>());  // shown from the stream: not again from the poll

    static void start(Context c) {
        if (!Prefs.configured(c)) return;
        if (Build.VERSION.SDK_INT >= 33 && c.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) return;
        try {
            c.startForegroundService(new Intent(c, EventService.class));
        } catch (Exception ignored) {
            // If Android didn't allow starting from the background, it is tried again when the app opens.
        }
    }

    static void channels(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        NotificationChannel st = new NotificationChannel(CH_STATUS, c.getString(R.string.ch_status), NotificationManager.IMPORTANCE_MIN);
        st.setDescription(c.getString(R.string.ch_status_desc));
        st.setShowBadge(false);
        NotificationChannel ask = new NotificationChannel(CH_ASK, c.getString(R.string.ch_ask), NotificationManager.IMPORTANCE_HIGH);
        ask.setDescription(c.getString(R.string.ch_ask_desc));
        NotificationChannel al = new NotificationChannel(CH_ALERT, c.getString(R.string.ch_alerts), NotificationManager.IMPORTANCE_DEFAULT);
        al.setDescription(c.getString(R.string.ch_alerts_desc));
        nm.createNotificationChannel(st);
        nm.createNotificationChannel(ask);
        nm.createNotificationChannel(al);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        channels(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        Notification n = statusNotification(getString(R.string.connecting));
        if (Build.VERSION.SDK_INT >= 34) startForeground(ID_STATUS, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_SPECIAL_USE);
        else startForeground(ID_STATUS, n);
        if (!running) {
            running = true;
            sse = new Thread(this::sseLoop, "alice-sse");
            poll = new Thread(this::pollLoop, "alice-poll");
            sse.start();
            poll.start();
            now = this;
            WakeReceiver.plan(this);
        }
        return START_STICKY;
    }

    @Override
    public void onDestroy() {
        running = false;
        if (now == this) now = null;
        WakeReceiver.cancel(this);
        if (sse != null) sse.interrupt();
        if (poll != null) poll.interrupt();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }

    private Notification statusNotification(String text) {
        return new Notification.Builder(this, CH_STATUS)
                .setSmallIcon(R.drawable.ic_notify)
                .setContentTitle("ALICE")
                .setContentText(text)
                .setOngoing(true)
                .setShowWhen(false)
                .setContentIntent(openApp(this, null, 0))
                .build();
    }

    // The status line says which way the phone is connected.
    private String connectedText() {
        return getString(Prefs.cloud(this) ? R.string.status_connected_cloud
                : Prefs.viaAccount(this) ? R.string.status_connected_account
                : Prefs.viaRelay(this) ? R.string.status_connected_relay : R.string.status_connected);
    }

    private void setStatus(String text) {
        NotificationManager nm = getSystemService(NotificationManager.class);
        if (nm != null) nm.notify(ID_STATUS, statusNotification(text));
    }

    static PendingIntent openApp(Context c, String tab, int req) {
        Intent i = new Intent(c, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        if (tab != null) i.putExtra("tab", tab);
        return PendingIntent.getActivity(c, req, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    /** An alert or question notification. With a permId it gets "Allow / Deny" buttons. */
    static void notifyAlert(Context c, String title, String body, String tag, String tab, String permId) {
        notifyAlert(c, title, body, tag, tab, permId, false);
    }

    static void notifyAlert(Context c, String title, String body, String tag, String tab, String permId, boolean send) {
        channels(c);
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        int id = tag == null ? (int) (System.currentTimeMillis() & 0x7fffffff) : (tag.hashCode() & 0x7fffffff) | 0x100;
        Notification.Builder b = new Notification.Builder(c, permId != null || "bell".equals(tab) ? CH_ASK : CH_ALERT)
                .setSmallIcon(R.drawable.ic_notify)
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new Notification.BigTextStyle().bigText(body))
                .setAutoCancel(true)
                .setGroup(GROUP)
                .setContentIntent(openApp(c, tab, id));
        if (permId != null) {
            b.setCategory(Notification.CATEGORY_MESSAGE);
            Notification.Action.Builder yes = new Notification.Action.Builder(null, c.getString(send ? R.string.perm_send : R.string.perm_allow), ActionReceiver.pending(c, permId, "y", id));
            if (Build.VERSION.SDK_INT >= 31) yes.setAuthenticationRequired(true);  // a yes only from who can unlock the phone
            b.addAction(yes.build());
            b.addAction(new Notification.Action.Builder(null, c.getString(R.string.perm_deny), ActionReceiver.pending(c, permId, "n", id)).build());
        }
        nm.notify(id, b.build());
    }

    static void cancel(Context c, String tag) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm != null && tag != null) nm.cancel((tag.hashCode() & 0x7fffffff) | 0x100);
    }

    /** The account or the paired PC is gone: its replies, questions and calls leave the shade, with their buttons. Not
     *  the status line (the running service's own, it goes when that stops) nor the app's update notice. */
    static void cancelAlerts(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        for (StatusBarNotification n : nm.getActiveNotifications()) {
            if (n.getId() != ID_STATUS && n.getId() != Updater.ID_UPDATE) nm.cancel(n.getTag(), n.getId());
        }
    }

    /* ---------------------------------------------------------------- event stream */
    /** What the stream listens to now: the cloud, or one of the ways to the computer. */
    private String place() {
        String who = AccountHome.pc(this);  // and whose: another account or key at the same place is another stream
        try {
            if (!AccountHome.server(this).isEmpty()) who += " " + AccountHome.client(this).account();
        } catch (AccountError ignored) {
            // no account to tell apart
        }
        String way = Prefs.cloud(this) ? "cloud" : Prefs.viaAccount(this) + " " + Prefs.base(this);
        return way + " " + who + " " + Prefs.token(this).hashCode();  // the key's hash, never the key
    }

    private static void nap(long ms) throws InterruptedException {
        long end = SystemClock.elapsedRealtime() + ms;
        synchronized (NAP) { NAP.wait(Math.max(1, end - SystemClock.elapsedRealtime())); }
    }

    /** Doze cut the network and the phone is awake for a moment (WakeReceiver): look now, not when the rest is over. A
     *  stream that has said nothing for longer than its sign of life takes is dead, and is opened again. */
    static boolean nudge() {
        EventService s = now;
        if (s == null || !s.running) return false;
        Runnable c = s.cut;
        if (c != null && SystemClock.elapsedRealtime() - s.heard > 60_000) c.run();
        synchronized (NAP) { NAP.notifyAll(); }
        return true;
    }

    private void sseLoop() {
        long wait = 2000;
        while (running) {
            if (!Prefs.configured(this)) {  // signed out: there is nothing to listen to
                running = false;
                stopSelf();
                return;
            }
            HttpURLConnection h = null;
            Tunnel.Response t = null;
            AccountClient.Stream cloud = null;
            try {
                Prefs.pick(this);  // the right address if the network changed (home Wi-Fi / mobile data)
                String at = place();
                InputStream in;
                if (Prefs.cloud(this)) {
                    cloud = AccountHome.client(this).open("GET", CloudWeb.EVENTS_PATH, null, 60_000);
                    if (cloud.status != 200) throw new IOException("HTTP " + cloud.status);
                    in = cloud.body;
                } else if (Prefs.viaAccount(this)) {
                    // Through the ALICE account: the same event stream, signed and end-to-end encrypted.
                    Map<String, String> head = new HashMap<>();
                    head.put("Accept", "text/event-stream");
                    t = AccountHome.tunnel(this).request("GET", STREAM, head, null).idle(100);
                    if (t.status != 200) throw new IOException("HTTP " + t.status);
                    in = t.body;
                } else {
                    h = Prefs.open(this, Prefs.base(this), STREAM);
                    h.setConnectTimeout(6000);
                    h.setReadTimeout(100_000);  // when idle the server sends a keep-alive line every 40 s (an older one: 15 s)
                    h.setRequestProperty("Accept", "text/event-stream");
                    in = h.getInputStream();
                }
                heard = SystemClock.elapsedRealtime();
                final HttpURLConnection way = h;
                final Tunnel.Response tunnel = t;
                final AccountClient.Stream sky = cloud;
                cut = () -> new Thread(() -> {  // not on the receiver's thread: closing may wait for the network
                    if (way != null) way.disconnect();
                    if (tunnel != null) tunnel.close();
                    if (sky != null) sky.close();
                }, "alice-cut").start();
                try (BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
                    setStatus(connectedText());
                    wait = 2000;
                    String line;
                    while (running && (line = r.readLine()) != null) {
                        // Another way, account or key since the stream opened: this line isn't for the phone any more
                        // (a line comes at least every 40 s).
                        heard = SystemClock.elapsedRealtime();
                        if (!at.equals(place())) break;
                        if (line.startsWith("data:")) handle(line.substring(5).trim());
                    }
                    if (running) setStatus(getString(R.string.connecting));  // closed: not connected until it opens again
                }
            } catch (Lan.NotProved e) {
                if (running) setStatus(getString(e.why == LanProof.Answer.NONE ? R.string.status_unreachable : R.string.status_not_proved));
            } catch (Exception e) {
                if (running) setStatus(getString(R.string.status_unreachable));
            } finally {
                cut = null;
                if (h != null) h.disconnect();
                if (t != null) t.close();
                if (cloud != null) cloud.close();
            }
            try { nap(wait); } catch (InterruptedException e) { return; }
            wait = Math.min(wait * 2, 60000);
        }
    }

    private void handle(String data) {
        try {
            JSONObject ev = new JSONObject(data);
            String type = ev.optString("type");
            if (Prefs.cloud(this)) {
                String sid = ev.optString("sid");
                if ("stream_end".equals(type)) {
                    // the text the turn has written so far; notified once the turn is over
                    if (!ev.optString("text").trim().isEmpty()) cloudReply.put(sid, ev.optString("text").trim());
                } else if ("turn_done".equals(type)) {
                    String text = cloudReply.remove(sid);
                    boolean failed = cloudFailed.remove(sid);
                    // A cloud reply is complete: say so once, unless the app is in front, the turn was stopped by
                    // the user, or its error was notified already.
                    if (text != null && !failed && !"stopped".equals(ev.optString("outcome")) && !MainActivity.visible) {
                        notifyAlert(this, "ALICE", text.length() > 240 ? text.substring(0, 240) + "…" : text,
                                "reply-" + sid, null, null);
                    }
                } else if ("error".equals(type) && !ev.optString("text").isEmpty()) {
                    cloudFailed.add(sid);
                    // A cloud turn that failed (no model, every model failed, a server error) says so (#1214): under
                    // the reply's tag, so it takes the place of the reply's notification instead of adding one.
                    if (!MainActivity.visible) {
                        notifyAlert(this, getString(R.string.cloud_turn_failed), ev.optString("text").trim(),
                                "reply-" + sid, null, null);
                    }
                }
                return;
            }
            if ("status".equals(type)) {  // the first word of every stream: what was asked while none was open
                JSONArray open = ev.optJSONArray("pending");
                for (int i = 0; open != null && i < open.length(); i++) {
                    JSONObject p = open.optJSONObject(i);
                    if (p != null && !told.contains(p.optString("id")) && ("permission".equals(p.optString("type")) || "ask_choice".equals(p.optString("type")))) handle(p.toString());
                }
                return;
            }
            if ("permission".equals(type) || "ask_choice".equals(type)) told.add(ev.optString("id"));
            if ("permission".equals(type)) {
                boolean send = "send".equals(ev.optString("risk"));
                String name = ev.optString("name");
                String what = getString(send ? R.string.perm_what_send : "run_command".equals(name) ? R.string.perm_what_command : R.string.perm_what_do);
                notifyAlert(this, getString(send ? R.string.perm_title_send : R.string.perm_title), what + " " + ev.optString("summary"),
                        "perm-" + ev.optString("id"), "bell", ev.optString("id"), send);
            } else if ("reply_done".equals(type)) {
                // ALICE finished a reply or a background task (#1018). The computer decides whether the phone should
                // hear about it (you are away from it, or you last used ALICE here); with the app in front you see it.
                if (ev.optBoolean("job")) {  // a reminder that is due: no page shows it, so also with the app in front
                    if (seenReminders.add(ev.optString("title") + "\n" + ev.optString("text"))) {
                        notifyAlert(this, ev.optString("title"), ev.optString("text"), "reply-" + ev.optString("sid"), "bell", null);
                    }
                } else if (ev.optBoolean("phone") && !MainActivity.visible) {
                    notifyAlert(this, ev.optString("title"), ev.optString("text"), "reply-" + ev.optString("sid"), null, null);
                }
            } else if ("ask_choice".equals(type)) {
                notifyAlert(this, getString(R.string.ask_title), ev.optString("question"), "perm-" + ev.optString("id"), "bell", null);
            } else if ("call".equals(type)) {
                // With the app in front the page opens the call screen (ringer included); otherwise a full-screen call notification.
                if (!MainActivity.visible) Calls.notifyIncoming(this, ev.optString("id"), ev.optString("reason"), ev.optString("text"));
            } else if ("call_state".equals(type)) {
                if (!"ringing".equals(ev.optString("state"))) Calls.cancel(this);
            } else if ("call_end".equals(type)) {
                Calls.ring(this, false);
                if ("missed".equals(ev.optString("reason"))) Calls.missed(this, ev.optString("text"));
                else Calls.cancel(this);
            } else if ("permission_done".equals(type) || "ask_choice_done".equals(type)) {
                told.remove(ev.optString("id"));
                cancel(this, "perm-" + ev.optString("id"));
                setStatus(connectedText());
            }
        } catch (Exception ignored) {
        }
    }

    /* ---------------------------------------------------------------- alerts and project questions */
    private void pollLoop() {
        boolean first = Prefs.lastEventTs(this) == 0;
        while (running) {
            if (Prefs.cloud(this)) {  // nothing to poll in the cloud: no alerts or projects; only the app's own update check
                try { Updater.check(this, false); } catch (Exception ignored) { }
                try { nap(60000); } catch (InterruptedException e) { return; }
                continue;
            }
            try {
                JSONObject st = new JSONObject(Api.get(this, "/api/remote/status"));
                JSONArray evs = st.optJSONArray("events");
                double last = Prefs.lastEventTs(this), newest = last;
                if (evs != null) {
                    for (int i = evs.length() - 1; i >= 0; i--) {
                        JSONObject e = evs.getJSONObject(i);
                        double ts = e.optDouble("ts", 0);
                        if (ts <= last) continue;
                        newest = Math.max(newest, ts);
                        String sev = e.optString("severity");
                        // Old events aren't notified on the first run; after that, only warnings, critical ones and
                        // reminders the stream didn't bring (no connection when they were due).
                        boolean reminder = "info".equals(sev) && e.optBoolean("phone")
                                && !seenReminders.remove(e.optString("title") + "\n" + e.optString("body"));
                        if (!first && (reminder || "warn".equals(sev) || "critical".equals(sev))) {
                            notifyAlert(this, e.optString("title"), e.optString("body"), "ev-" + ts, "bell", null);
                        }
                    }
                }
                if (newest > last) Prefs.setLastEventTs(this, newest);
                JSONArray projects = new JSONArray(Api.get(this, "/api/projects"));
                Set<String> seen = Prefs.seenQuestions(this), open = new HashSet<>();
                for (int i = 0; i < projects.length(); i++) {
                    JSONObject p = projects.getJSONObject(i);
                    if (p.optInt("questions") <= 0) continue;
                    String key = p.optString("id") + ":" + p.optInt("questions");
                    open.add(key);
                    if (!seen.contains(key) && !first) {
                        notifyAlert(this, getString(R.string.project_question), p.optString("title"), "proj-" + p.optString("id"), "bell", null);
                    }
                }
                Prefs.setSeenQuestions(this, open);
                first = false;
                Updater.check(this, false);  // a new release on GitHub? (looks once a day, #1214)
            } catch (Exception ignored) {
                // the computer is asleep or there's no network: again next round
            }
            PowerManager power = getSystemService(PowerManager.class);
            // in a pocket half as often: questions, replies and reminders come through the stream anyway
            try { nap(power == null || power.isInteractive() ? 60_000 : 120_000); } catch (InterruptedException e) { return; }
        }
    }
}
