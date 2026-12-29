package com.hayatexe.alice;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.media.AudioAttributes;
import android.media.Ringtone;
import android.media.RingtoneManager;
import android.net.Uri;
import android.os.Build;
import android.os.VibrationEffect;
import android.os.Vibrator;

import java.util.UUID;

/**
 * ALICE calling: a ringer while the app is open, an incoming-call notification while it's closed (full screen,
 * Answer / Decline). The call itself runs in the phone interface (m.js, the CALL section).
 */
final class Calls {
    static final String CH_CALL = "call";
    static final int ID_CALL = 4, ID_MISSED = 5;
    private static Ringtone tone;

    private Calls() {}

    /* ---------------------------------------------------------------- ringer (app in front) */
    static synchronized void ring(Context c, boolean on) {
        Vibrator v = c.getSystemService(Vibrator.class);
        if (!on) {
            if (tone != null) tone.stop();
            tone = null;
            if (v != null) v.cancel();
            return;
        }
        if (tone != null && tone.isPlaying()) return;
        try {
            Uri u = RingtoneManager.getActualDefaultRingtoneUri(c, RingtoneManager.TYPE_RINGTONE);
            if (u == null) u = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE);
            tone = RingtoneManager.getRingtone(c, u);
            if (tone != null) {
                tone.setAudioAttributes(new AudioAttributes.Builder().setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
                if (Build.VERSION.SDK_INT >= 28) tone.setLooping(true);
                tone.play();
            }
        } catch (Exception ignored) {
            tone = null;
        }
        if (v != null && v.hasVibrator()) v.vibrate(VibrationEffect.createWaveform(new long[]{0, 700, 900}, 0));
    }

    /* ---------------------------------------------------------------- notification (app closed) */
    static void channel(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        NotificationChannel old = nm.getNotificationChannel(CH_CALL);
        if (old != null) {  // only the name and description can change on an existing channel: follow the phone's language
            old.setName(c.getString(R.string.ch_calls));
            old.setDescription(c.getString(R.string.ch_calls_desc));
            nm.createNotificationChannel(old);
            return;
        }
        NotificationChannel ch = new NotificationChannel(CH_CALL, c.getString(R.string.ch_calls), NotificationManager.IMPORTANCE_HIGH);
        ch.setDescription(c.getString(R.string.ch_calls_desc));
        ch.setSound(RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE), new AudioAttributes.Builder()
                .setUsage(AudioAttributes.USAGE_NOTIFICATION_RINGTONE).setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION).build());
        ch.enableVibration(true);
        ch.setVibrationPattern(new long[]{0, 700, 900, 700, 900});
        ch.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(ch);
    }

    static Intent open(Context c, String id, String action, String once) {
        Intent i = new Intent(c, MainActivity.class);
        i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_SINGLE_TOP);
        i.putExtra("call_id", id);
        i.putExtra("call_action", action);
        i.putExtra("call_once", once);
        return i;
    }

    static void notifyIncoming(Context c, String id, String reason, String text) {
        channel(c);
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        String once = UUID.randomUUID().toString();  // this notification's own, good for one opening (takeOnce)
        Prefs.setCallOnce(c, once);
        PendingIntent show = PendingIntent.getActivity(c, 41, open(c, id, "show", once), flags);
        PendingIntent answer = PendingIntent.getActivity(c, 42, open(c, id, "answer", once), flags);
        Intent dec = new Intent(c, ActionReceiver.class).putExtra("call_id", id).putExtra("notif", ID_CALL);
        PendingIntent decline = PendingIntent.getBroadcast(c, 43, dec, flags);
        Notification.Builder b = new Notification.Builder(c, CH_CALL)
                .setSmallIcon(R.drawable.ic_notify)
                .setContentTitle(c.getString(R.string.call_incoming))
                .setContentText(reason == null || reason.isEmpty() ? text : reason)
                .setCategory(Notification.CATEGORY_CALL)
                .setOngoing(true)
                .setAutoCancel(true)
                .setTimeoutAfter(45000)
                .setContentIntent(show)
                .setFullScreenIntent(show, true)
                .addAction(new Notification.Action.Builder(null, c.getString(R.string.call_decline), decline).build())
                .addAction(new Notification.Action.Builder(null, c.getString(R.string.call_answer), answer).build());
        Notification n = b.build();
        n.flags |= Notification.FLAG_INSISTENT;  // keep ringing until it is answered
        nm.notify(ID_CALL, n);
    }

    /** True when once is what the last incoming-call notification carries; it doesn't pass a second time. */
    static boolean takeOnce(Context c, String once) {
        if (once == null || !once.equals(Prefs.callOnce(c))) return false;
        Prefs.setCallOnce(c, null);
        return true;
    }

    static void cancel(Context c) {
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm != null) nm.cancel(ID_CALL);
    }

    static void missed(Context c, String text) {
        cancel(c);
        EventService.channels(c);
        NotificationManager nm = c.getSystemService(NotificationManager.class);
        if (nm == null) return;
        nm.notify(ID_MISSED, new Notification.Builder(c, EventService.CH_ASK)
                .setSmallIcon(R.drawable.ic_notify)
                .setContentTitle(c.getString(R.string.call_missed))
                .setContentText(text)
                .setStyle(new Notification.BigTextStyle().bigText(text))
                .setAutoCancel(true)
                .setContentIntent(EventService.openApp(c, "chat", ID_MISSED))
                .build());
    }
}
