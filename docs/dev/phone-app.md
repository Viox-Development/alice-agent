# Phone app

How the Android app (`android/`) and the phone interface are built, how they talk to ALICE, and how the app is released.
For users: [Phone](../guide/phone.md).

## The interface is one, the places are many

The screens are web pages: `m.html` with `m*.js` and `dm*.js` in `alice/app/static/`. `scripts/bundle_phone_ui.py` copies
them with styles, fonts and translations into the APK when it is built. So the app opens at once, also without a computer.

They load from `https://appassets.androidplatform.net` and get their data through one object, `Backend`
(`alice/app/static/backend.js`). Behind it is one of these, and the screens don't know which:

- ALICE on the computer, directly at home
- the same through the relay or the ALICE account
- the cloud

A message written offline waits in the outbox and carries a `client_message_id`, so the server never takes it twice.
Signing out, or pairing with another computer, deletes what was kept on the phone.

An older ALICE without the API below gets its own page opened in the app instead.

## The API

The phone port (`[phone] port`, 8765) answers `/api/v1/<name>` like `/api/<name>` and adds the header
`X-Alice-Api-Version`. `GET /api/v1/hello` is the handshake:

| Field | |
|---|---|
| `api_version`, `api_versions` | what this ALICE speaks |
| `min_app_version` | the oldest app it works with; an older one asks to be updated |
| `core_version` | ALICE's version, with the interface language |

The key goes in `X-Alice-Token` or `Authorization: Bearer`. It is kept in `~/.alice/phone-token`;
`alice phone --new-token` makes a new one. Only the app's own origin may call `/api/v1` from another origin. For a
development copy of the interface, add its origin to `ALICE_APP_ORIGINS`.

On the home network this is plain HTTP, which is why the phone's browser gives such a page no microphone and calls need
the app.

### The home address

`http://192.168.1.24:8765` can be anybody's computer on another network. So the key goes only to an `https` address (the
relay); at the home address the app does this (`LanProof.java`, `Lan.java`, `makeLan` in `backend.js`, `lan_*` in
`alice/app/phone.py`):

1. The app asks `GET /api/v1/lan/proof?n=<nonce>`, 32 new random bytes in hex, without any key.
2. ALICE answers `{"until", "proof"}`, with `proof = HMAC(key, "alice-lan/1\nproof\n<address>\n<nonce>\n<until>")`.
   `<address>` is the IP and port of her own end of the connection, so an answer fetched elsewhere doesn't fit.
3. The app compares it for the address it dialled. If it isn't right, nothing else goes there.
4. In the key's place it sends the pass `lan1.<until>.HMAC(key, "alice-lan/1\npass\n<address>\n<until>")`. ALICE works it
   out again, so she keeps no list. It ends after ten minutes, at another address, and with a new key.
5. The app asks again every minute and on every other network. `MainActivity.lanGate` holds all the page's requests to it.

Requests that come through the relay, the account or a forwarded port get no answer, and a pass doesn't work there. An
ALICE without the endpoint answers 403. Then the app takes the account or the relay; without either it asks the user, and
the yes counts for this network while the app runs. Once a computer has proved itself, a 403 isn't taken for an older
ALICE any more.

A browser can't check anything before it opens the page. It gets a pass as its cookie, for the home address and 400 days,
so the key crosses the network only with the QR code's address.

HTTP stays readable for whoever is on the same network: what is sent, and a pass, which works from there until it ends.
The PC's own page in the app (a WebView without document-start scripts) can't ask again and gets a pass for a day.
Somebody who stands between the phone and the computer can also change what is sent.

A watch or an automation can send a heart rate: `POST /api/watch` with `X-Alice-Token` and `{"hr": 88}`.

## The cloud

With the cloud chosen, the page asks `https://cloud.alice.invalid/api/v1/<op>`. The app answers that address itself
(`CloudWeb.java`): it signs each request with the phone's device keys and sends it to
`<server>/v1/app/api/v1/<op>`. The keys never reach the page. The operations and limits are in
[Server](../SERVER.md#cloud-chats-for-the-phone).

## Releases

`.github/workflows/android.yml` builds and tests on pull requests that touch the app, the phone interface or its
translations. For a published `vX.Y.Z` release it attaches three files:

| File | |
|---|---|
| `ALICE.apk` | the app |
| `ALICE.apk.sha256` | its checksum, which the app checks |
| `ALICE.apk.json` | the build number, which the app compares with its own |

The app looks once a day (`Updater.java`), never at drafts or pre-releases. It downloads from GitHub, checks the SHA-256
and installs with Android's package installer.

### Signing

Android accepts an update only with the same key as before. The key is in the repository's Actions secrets:
`ALICE_KEYSTORE_B64` (the `.jks` file in base64), `ALICE_KEYSTORE_PASSWORD` and, if its name isn't `alice`,
`ALICE_KEY_ALIAS`. Without them the APK is built but not published. Before attaching, `python -m alice.app.apk_cert`
checks that the new one has the same signature as the last.
