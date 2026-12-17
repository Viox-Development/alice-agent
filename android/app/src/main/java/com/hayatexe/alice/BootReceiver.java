package com.hayatexe.alice;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

/** The notification service starts by itself when the phone boots or the app is updated. */
public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        if (Intent.ACTION_MY_PACKAGE_REPLACED.equals(i.getAction())) Updater.installed(c);  // the update went in
        EventService.start(c);
    }
}
