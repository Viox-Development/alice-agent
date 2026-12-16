package com.hayatexe.alice.account;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** The phone in tests/test_account_java.py::test_the_android_code_signs_in_and_reaches_the_pc, the same steps as
 * tests/js/phone_e2e.js: one JSON line in and one out per step. Run by that Python test when it finds the jars. */
public final class PhoneE2e {
    private PhoneE2e() {}

    public static void main(String[] args) throws Exception {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        JSONObject job = new JSONObject(in.readLine());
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
        AccountClient phone = new AccountClient(job.getString("url"), keys, "phone", "Test phone", store, null);
        String state = phone.signIn(job.getString("name"), job.getString("password"), job.getString("totp"));
        say(new JSONObject().put("state", state).put("device", keys.deviceId).put("code", phone.approvalCode())
                .put("fingerprint", AccountCrypto.fingerprint(keys.publicKeys)));

        JSONObject go = new JSONObject(in.readLine());
        AccountClient again = new AccountClient(job.getString("url"), keys, "phone", "Test phone", store, null);
        JSONObject out = new JSONObject();
        out.put("state", again.refreshState());
        out.put("session_has_plain_tokens", saved[0].toString().contains(phone.accessToken()));
        out.put("fingerprint", again.logState().fingerprint());
        JSONArray computers = new JSONArray();
        for (AccountClient.Computer c : again.computers()) computers.put(new JSONObject().put("id", c.id).put("online", c.online));
        out.put("computers", computers);

        Tunnel tunnel = new Tunnel(again, go.getString("pc"));
        Tunnel.Response got = tunnel.request("GET", "/api/state", Collections.singletonMap("Accept", "application/json"), null);
        out.put("state_answer", new JSONObject().put("status", got.status).put("type", got.headers.get("Content-Type"))
                .put("body", got.text()));
        StringBuilder long_ = new StringBuilder();
        for (int i = 0; i < 1000; i++) long_.append("ğüş ");
        Tunnel.Response echo = tunnel.request("POST", "/api/echo", null, long_.toString().getBytes(StandardCharsets.UTF_8));
        out.put("echo", new JSONObject().put("status", echo.status).put("body", echo.text()));
        ExecutorService pool = Executors.newFixedThreadPool(2);
        Future<String> a = pool.submit(() -> tunnel.request("GET", "/api/a", null, null).text());
        Future<String> b = pool.submit(() -> tunnel.request("GET", "/api/b", null, null).text());
        out.put("both", new JSONArray().put(a.get()).put(b.get()));
        pool.shutdown();
        Tunnel.Response events = tunnel.request("GET", "/api/events", null, null);
        List<String> first = new ArrayList<>();
        InputStream body = events.body;
        byte[] buf = new byte[4096];
        StringBuilder text = new StringBuilder();
        while (text.indexOf("data: 1\n\n") < 0) {
            int n = body.read(buf);
            if (n < 0) break;
            text.append(new String(buf, 0, n, StandardCharsets.UTF_8));
        }
        first.add(text.toString());
        events.close();
        out.put("events", new JSONArray(first));
        out.put("refused", tunnel.refused());
        say(out);
        System.exit(0);
    }

    private static void say(JSONObject x) {
        System.out.println(x.toString());
        System.out.flush();
    }
}
