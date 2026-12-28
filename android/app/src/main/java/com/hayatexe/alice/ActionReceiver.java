package com.hayatexe.alice;

import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.widget.Toast;

import org.json.JSONObject;

/** "Allow" / "Deny" in a notification: sends the answer to the computer without opening the app. */
public class ActionReceiver extends BroadcastReceiver {
    static PendingIntent pending(Context c, String permId, String answer, int notifId) {
        Intent i = new Intent(c, ActionReceiver.class);
        i.putExtra("id", permId);
        i.putExtra("answer", answer);
        i.putExtra("notif", notifId);
        int req = (permId + answer).hashCode();
        return PendingIntent.getBroadcast(c, req, i, PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
    }

    @Override
    public void onReceive(Context c, Intent i) {
        String callId = i.getStringExtra("call_id");
        if (callId != null) {  // "Decline" on an incoming call: hang up without opening the app
            Calls.cancel(c);
            decline(c, callId, i.getIntExtra("notif", 0));
            return;
        }
        String id = i.getStringExtra("id"), answer = i.getStringExtra("answer");
        int notif = i.getIntExtra("notif", 0);
        PendingResult pr = goAsync();
        new Thread(() -> {
            String msg;
            try {
                JSONObject body = new JSONObject().put("id", id).put("answer", answer);
                Prefs.picked(c);
                JSONObject r = new JSONObject(Api.post(c, "/api/permission", body.toString()));
                msg = r.optBoolean("ok", true) ? c.getString("y".equals(answer) ? R.string.action_allowed : R.string.action_denied)
                        : r.optString("error", c.getString(R.string.action_failed));
                NotificationManager nm = c.getSystemService(NotificationManager.class);
                if (nm != null) nm.cancel(notif);
            } catch (Exception e) {
                msg = c.getString(R.string.unreachable);
            }
            final String m = msg;
            new android.os.Handler(android.os.Looper.getMainLooper()).post(() -> Toast.makeText(c, m, Toast.LENGTH_SHORT).show());
            pr.finish();
        }).start();
    }

    private void decline(Context c, String callId, int notif) {
        PendingResult pr = goAsync();
        new Thread(() -> {
            String msg;
            try {
                JSONObject body = new JSONObject().put("id", callId);
                Prefs.picked(c);
                JSONObject r = new JSONObject(Api.post(c, "/api/call/decline", body.toString()));
                msg = r.optBoolean("ok", true) ? c.getString(R.string.call_declined) : r.optString("error", c.getString(R.string.action_failed));
                NotificationManager nm = c.getSystemService(NotificationManager.class);
                if (nm != null) nm.cancel(notif);
            } catch (Exception e) {
                msg = c.getString(R.string.unreachable);
            }
            final String m = msg;
            new android.os.Handler(android.os.Looper.getMainLooper()).post(() -> Toast.makeText(c, m, Toast.LENGTH_SHORT).show());
            pr.finish();
        }).start();
    }
}
