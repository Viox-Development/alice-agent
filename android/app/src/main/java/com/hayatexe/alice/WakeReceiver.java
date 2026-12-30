package com.hayatexe.alice;

import android.app.AlarmManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.os.SystemClock;

/**
 * A phone that lies still goes into Doze: Android cuts the network, and ALICE's question or alert came when the phone was
 * picked up. An alarm that is allowed in Doze wakes it for a few seconds now and then, and EventService looks at once.
 * No exact alarm: it needs no permission, and Android may put it together with others.
 */
public class WakeReceiver extends BroadcastReceiver {
    private static final long EVERY = 15 * 60_000, LOOK = 8_000;  // LOOK: under the 10 s a receiver may take

    static void plan(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        if (am != null) am.setAndAllowWhileIdle(AlarmManager.ELAPSED_REALTIME_WAKEUP, SystemClock.elapsedRealtime() + EVERY, pending(c));
    }

    static void cancel(Context c) {
        AlarmManager am = c.getSystemService(AlarmManager.class);
        if (am != null) am.cancel(pending(c));
    }

    private static PendingIntent pending(Context c) {
        return PendingIntent.getBroadcast(c, 0, new Intent(c, WakeReceiver.class), PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    @Override
    public void onReceive(Context c, Intent i) {
        if (!EventService.nudge()) {  // the service was ended: started again if Android lets it, and it plans the next one
            EventService.start(c);
            return;
        }
        plan(c);
        PendingResult r = goAsync();  // the phone stays awake until finish()
        new Thread(() -> {
            try { Thread.sleep(LOOK); } catch (InterruptedException ignored) { } finally { r.finish(); }
        }, "alice-wake").start();
    }
}
