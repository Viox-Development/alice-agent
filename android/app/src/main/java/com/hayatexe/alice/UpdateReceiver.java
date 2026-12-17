package com.hayatexe.alice;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageInstaller;
import android.os.Build;

/** The package installer's answer: if Android wants confirmation, open it (when the app is in front) or ask with a notification. */
public class UpdateReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        int status = i.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE);
        Updater.log(c, "installer answered: status " + status);
        if (status == PackageInstaller.STATUS_PENDING_USER_ACTION) {
            Intent confirm = Build.VERSION.SDK_INT >= 33
                    ? i.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class)
                    : i.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirm == null) return;
            confirm.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            if (MainActivity.visible) {
                try {
                    c.startActivity(confirm);
                    return;
                } catch (Exception ignored) {
                    // couldn't open it from the background: fall back to a notification
                }
            }
            Updater.notify(c, c.getString(R.string.update_ready_title), c.getString(R.string.update_ready_body), confirm);
        } else if (status == PackageInstaller.STATUS_FAILURE_CONFLICT || status == PackageInstaller.STATUS_FAILURE_INCOMPATIBLE) {
            Updater.installFailed(c, c.getString(R.string.update_conflict_body));
            Updater.notify(c, c.getString(R.string.update_failed_title), c.getString(R.string.update_conflict_body), null);
        } else if (status == PackageInstaller.STATUS_FAILURE_STORAGE) {
            Updater.clearDownloads(c);
            Updater.installFailed(c, c.getString(R.string.update_err_storage));
            Updater.notify(c, c.getString(R.string.update_failed_title), c.getString(R.string.update_err_storage), null);
        } else if (status == PackageInstaller.STATUS_FAILURE_INVALID) {
            // A damaged file: drop it, so the next try downloads it from the start instead of continuing it.
            Updater.clearDownloads(c);
            Updater.installFailed(c, c.getString(R.string.update_err_corrupt));
            Updater.notify(c, c.getString(R.string.update_failed_title), c.getString(R.string.update_err_corrupt), null);
        } else if (status == PackageInstaller.STATUS_FAILURE_BLOCKED) {
            // Some phones (Xiaomi's security app among them) block installs by apps until the user allows it.
            Updater.installFailed(c, c.getString(R.string.update_install_blocked));
            Updater.notify(c, c.getString(R.string.update_failed_title), c.getString(R.string.update_install_blocked), null);
        } else if (status == PackageInstaller.STATUS_FAILURE_ABORTED) {
            // The user pressed "Cancel" on the confirmation screen: it is asked again at the next check.
            Updater.installFailed(c, c.getString(R.string.update_cancelled_body));
            Updater.notify(c, c.getString(R.string.update_cancelled_title), c.getString(R.string.update_cancelled_body), null);
        } else if (status != PackageInstaller.STATUS_SUCCESS) {
            // Other failures used to be swallowed silently: the user never saw why it didn't update (#461).
            String msg = i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
            String why = c.getString(R.string.update_install_failed, status + (msg != null && !msg.isEmpty() ? ": " + msg : ""));
            Updater.installFailed(c, why);
            Updater.notify(c, c.getString(R.string.update_failed_title), why, null);
        }
        if (status == PackageInstaller.STATUS_SUCCESS) Updater.clearDownloads(c);
        // STATUS_SUCCESS: Android restarts the app, and BootReceiver (MY_PACKAGE_REPLACED) starts the service.
    }
}
