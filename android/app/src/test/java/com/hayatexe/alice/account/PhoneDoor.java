package com.hayatexe.alice.account;

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.Map;

import org.json.JSONException;
import org.json.JSONObject;

/** The phone in tests/test_android_account.py: one JSON line in ({"do": what, ...}) and one out per step, each the call the
 * app's screens make. The session is loaded anew before every step, as after the app was closed. */
public final class PhoneDoor {
    private PhoneDoor() {}

    public static void main(String[] args) throws Exception {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        String[] saved = {null};
        AccountClient.Store store = new AccountClient.Store() {
            @Override public JSONObject load() {
                try {
                    return saved[0] == null ? null : new JSONObject(saved[0]);
                } catch (JSONException e) {
                    return null;
                }
            }

            @Override public void save(JSONObject d) { saved[0] = d.toString(); }
        };
        AccountCrypto.DeviceKeys keys = AccountCrypto.DeviceKeys.generate();
        String line;
        while ((line = in.readLine()) != null) {
            JSONObject job = new JSONObject(line), out = new JSONObject();
            try {
                if (job.getString("do").equals("new_keys")) keys = AccountCrypto.DeviceKeys.generate();
                else if (job.getString("do").equals("saved")) out.put("saved", saved[0]);
                else step(new AccountClient(job.getString("url"), keys, "phone", "Test phone", store, PhoneDoor::http), job, out);
            } catch (AccountError e) {
                out.put("error", e.getMessage()).put("code", e.code).put("status", e.status);
            }
            System.out.println(out);
            System.out.flush();
        }
    }

    /** AccountClient.http without its streamed body: with one, the desktop's Java (not Android's) hides a 401's text. */
    private static AccountClient.Answer http(String method, String url, Map<String, String> headers, byte[] body, int timeoutMs)
            throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url).openConnection();
        c.setReadTimeout(timeoutMs);
        c.setRequestMethod(method);
        for (Map.Entry<String, String> h : headers.entrySet()) c.setRequestProperty(h.getKey(), h.getValue());
        if (body.length > 0) {
            c.setDoOutput(true);
            c.getOutputStream().write(body);
        }
        InputStream in = c.getResponseCode() >= 400 ? c.getErrorStream() : c.getInputStream();
        return new AccountClient.Answer(c.getResponseCode(), in == null ? new byte[0] : AccountClient.readAll(in, 8 << 20));
    }

    private static void step(AccountClient a, JSONObject job, JSONObject out) throws Exception {
        switch (job.getString("do")) {
            case "begin": {
                AccountClient.Link l = a.beginLink(job.optString("mode", "signin"));
                out.put("link", l.id).put("url", l.url).put("ends", l.ends);
                break;
            }
            case "state": out.put("state", a.linkState(job.getString("link"))); break;
            case "finish": {
                AliceLink back = AliceLink.parse(job.getString("back"));
                out.put("added", a.finishLink(back.link, back.code)).put("state", a.state());
                break;
            }
            case "set_up": out.put("recovery", a.setUp()); break;
            case "join": out.put("state", a.join(AliceLink.parse(job.getString("text")))).put("code", a.approvalCode()); break;
            case "refresh": out.put("state", a.refreshState()); break;
            case "text": out.put("text", a.approvalText(a.approvalCode())); break;
            case "let_in": {
                AliceLink shown = AliceLink.parse(job.getString("text"));
                AccountClient.Waiting w = a.waiting(shown);
                a.approve(w, shown.code);
                out.put("name", w.name).put("kind", w.kind);
                break;
            }
            case "recover": a.recover(job.getString("recovery")); out.put("state", a.state()); break;
            case "new_recovery": out.put("recovery", a.newRecoveryCode()); break;
            case "give_again": a.giveAgain(); break;
            case "info": out.put("info", a.accountInfo()); break;
            case "remove_way": a.removeWay(job.getString("kind"), job.getString("id")); break;
            case "ask_reset": out.put("at", a.askReset()); break;
            case "stop_reset": a.stopReset(); break;
            case "start_over": out.put("recovery", a.startOver()).put("state", a.state()); break;
            case "delete": a.deleteAccount(); out.put("signed_in", a.signedIn()); break;
            case "sign_out": a.signOut(); out.put("signed_in", a.signedIn()); break;
            case "fingerprint": out.put("fingerprint", a.logState().fingerprint()); break;
            default: throw new IllegalArgumentException(job.toString());
        }
    }
}
