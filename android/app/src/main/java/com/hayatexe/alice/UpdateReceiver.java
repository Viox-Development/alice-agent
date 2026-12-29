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
        int id = i.getIntExtra(PackageInstaller.EXTRA_SESSION_ID, -1);
        if (!Updater.mine(c, id)) {
            Updater.log(c, "that was an older install (" + id + ")");
            return;
        }
        String said = i.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE);
        UpdateFlow.Outcome how = UpdateFlow.outcome(status, said);
        if (how == UpdateFlow.Outcome.ASKING) {
            Intent confirm = Build.VERSION.SDK_INT >= 33
                    ? i.getParcelableExtra(Intent.EXTRA_INTENT, Intent.class)
                    : i.getParcelableExtra(Intent.EXTRA_INTENT);
            if (confirm != null) Updater.asking(c, confirm);
            return;
        }
        Updater.ended(c);
        switch (how) {
            case DONE:
                Updater.clearDownloads(c);
                break;
            case SIGNER:
                failed(c, R.string.update_failed_title, c.getString(R.string.update_conflict_body));
                break;
            case STORAGE:
                Updater.clearDownloads(c);
                failed(c, R.string.update_failed_title, c.getString(R.string.update_err_storage));
                break;
            case CORRUPT:
                // A damaged file: drop it, so the next try downloads it from the start instead of continuing it.
                Updater.clearDownloads(c);
                failed(c, R.string.update_failed_title, c.getString(R.string.update_err_corrupt));
                break;
            case BLOCKED:
                // Some phones (Xiaomi's security app among them) block installs by apps until the user allows it.
                failed(c, R.string.update_blocked_title, c.getString(R.string.update_install_blocked));
                break;
            case CHECK_REFUSED:
                // The phone's own app check (Play Protect) said no. That is its decision: ALICE says so and stops.
                failed(c, R.string.update_blocked_title, c.getString(R.string.update_check_refused));
                break;
            case CANCELLED:
                failed(c, R.string.update_cancelled_title, c.getString(R.string.update_cancelled_body));
                break;
            default:
                // Other failures used to be swallowed silently: the user never saw why it didn't update (#461).
                failed(c, R.string.update_failed_title, c.getString(R.string.update_install_failed,
                        status + (said != null && !said.isEmpty() ? ": " + said : "")));
        }
        // STATUS_SUCCESS: Android restarts the app, and BootReceiver (MY_PACKAGE_REPLACED) starts the service.
    }

    private static void failed(Context c, int title, String why) {
        Updater.installFailed(c, why);
        Updater.notify(c, c.getString(title), why, null);
    }
}
