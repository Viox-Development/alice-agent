package com.hayatexe.alice;

import android.app.Notification;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;

/** Runs while a live call has the microphone (NativeMic): Android silences the microphone of an app that isn't on the
 *  screen, so without it a call went deaf as soon as the screen was off. Its notification says that ALICE is listening. */
public class CallService extends Service {
    private static final int ID_LISTENING = 6;  // 1-5: EventService, Updater, Calls

    /** Only from a screen that shows, which is where a call starts. startService: a call that ends at once may stop it
     *  before it has begun, which startForegroundService answers with a crash. */
    static void start(Context c) {
        try {
            c.startService(new Intent(c, CallService.class));
        } catch (RuntimeException ignored) {
            // not on the screen any more: the call goes on as long as Android lets it
        }
    }

    static void stop(Context c) { c.stopService(new Intent(c, CallService.class)); }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        EventService.channels(this);
        Notification n = new Notification.Builder(this, EventService.CH_STATUS)
                .setSmallIcon(R.drawable.ic_notify)
                .setContentTitle("ALICE")
                .setContentText(getString(R.string.call_listening))
                .setOngoing(true)
                .setContentIntent(EventService.openApp(this, null, 0))
                .build();
        try {
            if (Build.VERSION.SDK_INT >= 30) startForeground(ID_LISTENING, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            else startForeground(ID_LISTENING, n);
        } catch (RuntimeException e) {  // the permission was taken back, or the screen went off in between
            stopSelf();
        }
        return START_NOT_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}
