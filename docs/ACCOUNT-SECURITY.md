# The ALICE account: what protects it, and what doesn't

How the account and the cloud part of ALICE are built, against whom, and how that compares with published guidance. It
describes the code in this repository. Nobody outside the project has audited it and it carries no certification; read
"Meets" below as "we compared the code with the document and it does what the document asks", nothing more. How to run a
server is in [SERVER.md](SERVER.md); to report a hole, see [SECURITY.md](../SECURITY.md).

## In short

* The server can read what the cloud needs to answer you: the cloud chats, the files attached to them, and the AI
  sign-ins, keys and memory notes you let the cloud use. It has to, because it answers while your devices are off.
* The server can't read what goes only between your own devices: the devices vault (your chat list, the sign-ins you keep
  to your devices) and what your phone and your PC send each other.
* Signing in proves who you are. It doesn't open anything encrypted: a new device also needs a yes from one of your
  devices, or the recovery code.

## What is protected, and from whom

| Who | What they could try | What stands in the way |
|---|---|---|
| Someone on the internet | guess passwords or codes, flood the server with accounts or data | limits per address (a whole /64 network for IPv6), per name and per mailbox; Argon2id, two at a time; a time limit and a size limit for every request; limits per account and for the whole server |
| Someone who has your password, mailbox or Google account | sign in as you | their device stays outside until one of yours lets it in; you see the attempt in the device list. They can ask to start the account over, which takes seven days in which none of your devices is used, and leaves them an empty account |
| Someone who sends you their sign-in link | get your account onto their device | the finish code goes only from your browser to your own machine |
| Someone who steals a refresh token | use your session | the token works only together with the device's private key |
| Someone who copies the database or a backup | read vaults, guess passwords | vault items are encrypted, passwords are hashed with a key that isn't in the database, mail addresses are stored as keyed hashes; backups are encrypted and hold no key to what is sealed in them |
| Another account on the same server | read your data | every query is bound to the account that the signed request belongs to; chats run commands in a container of the account's own |
| Someone who takes over the running server | everything the server can read | they get the cloud chats and the cloud vaults. They don't get the devices vaults, can't add a device to an account unseen (the device list is signed by your devices; a first sign-in is the exception, see "A new device"), and can't write the notes your PC follows as instructions |
| Someone at your unlocked, signed-in PC | what you could do | letting a device in, removing one, a new recovery code, adding or removing a way to sign in, passkeys and deleting the account ask for a sign-in of the last ten minutes |

Out of scope: malware on your own devices, and an operator who changes the server's code to misuse what the cloud part
can read. If that matters to you, keep sign-ins and memory to your devices, or run your own server.

## How it works

**Keys.** Every device makes its own keys (Ed25519 for signatures, X25519 for encryption) and never sends the private
parts anywhere: they stay in the operating system's key store. Every request is signed by the device, over the method,
the path, the body, the time and a random number, and is accepted once.

**Vaults.** An account has two vaults with a random 256-bit key each. Items are sealed with AES-256-GCM, bound to the
account, the vault, the key's generation and the item's name. A vault's key is wrapped for each device separately
(X25519, HKDF-SHA256, AES-256-GCM); only the cloud vault's key is also wrapped for the server. Wrapped keys are signed by
the device that made them, and devices remember the key they have seen, so the server can't slip in one of its own.
What the server sees of any vault: the names, sizes and times of items.

**An account** belongs to a mail address its owner has proven, with a mailed code or with Google where Google runs the
mailbox (Gmail and Workspace). One address is one account, whichever of the two is used; Gmail's dots and plus names count
as one address. A passkey or a password with an authenticator is added later and opens no account by itself. Only on a
server that has neither mail nor Google can its owner make an invitation, which opens one account with a passkey or a
password, once, within a week.

**Signing in.** The app asks for a link and opens the server's page in the browser; there you use Google, a code sent to
your mail, or a passkey or password you have added. The page never touches a vault key or the recovery code: the
server delivers the page, so whatever the page could open, the server could too. The page hands a finish code to the app
through `127.0.0.1` or the app's own link, and the app completes the sign-in with a signed request.

A device belongs to one account until it is removed from it. The page says so before it offers a new account to a device
that already has one, and a device that was removed comes back only with new keys, waiting for approval like any other.

**Wrong passwords.** Five for one name and twenty altogether from one address in fifteen minutes; a device that is already
in the account doesn't wait because of its neighbours behind the same address, and passkeys never do. After 100 wrong
ones in a row the password works on the account's own devices, and elsewhere for three tries a day from one address and
twenty from all: guessing gets nowhere, and nobody can shut the owner out for good. Someone who goes on guessing every day
can keep a new device from using the password, and then the owner signs in another way.

**Google and mail.** Google is asked for `openid` and `email` only, with PKCE, a state and a nonce; the person is Google's
`sub`, and none of Google's tokens is kept. A Google account with the same address as an existing account isn't linked on
Google's word: a code to that mailbox comes first, and the mailbox is then told that Google was added. A mailed code has
six digits, lasts ten minutes and works in the browser that asked; a page allows five tries altogether, also with new
codes. The page answers the same, after the same work, whether the address has an account or not. How many codes a mailbox
gets is counted for each network that asks, so a stranger can't use up the owner's, and for all together, so nobody's
mailbox is flooded. When most of a day's mails are gone, the rest is kept for people who have an account; the page then
tells everyone alike that a code may not come. A device that is already in the account has a few codes of its own that
nobody else can use up.

A sign-in that was proven but not finished ends when the way it was proven with is removed or changed, so taking an
address or a password out of the account also shuts out whoever used it a minute before. An account always keeps one mail
address; to change it, add the new one first.

**A new device** waits until an approved one lets it in: by scanning a QR code, or by typing the code and comparing the
fingerprint it shows. The approval is an entry in a signed, chained device list that every device checks for itself. If
the server listed a device of its own, your devices would refuse it.

The limit of this: a device that has never seen the account has only the server's word for which list is the account's. The
QR code closes that gap, because it carries the hash of the list's first entry from the screen of a device you already
have. A device let in by typing a code, or by the recovery code, checks that the list is signed and unbroken, and from then
on that it only grows, but a server that lied from the very first moment could show it another account.

An account has at most twenty devices and ten that wait; one that waits and doesn't come back is forgotten after a month.

**Removing a device** ends its session at once and gives both vaults new keys, so it can't read anything written later. What
it had already read it may have kept. The device that removes another writes nothing under the old keys, whatever the server
says about the change.

**Memory notes** you let the cloud use are copied to the server and stay there when you turn that off, until you delete them
there or delete the account; turning it off only stops new ones.

**The recovery code** is made by the app, shown once, and stands for a random 256-bit key that also wraps the vault keys.
The server stores only a hash of a separate value derived from it. Making a new one ends the old one.

**When everything is lost** (every device and the recovery code), nobody can open what is in the vaults, the server
included. The owner can ask to start over: after seven days the account is emptied and can be used again. Until then
every device still in the account shows the request and can stop it, using one of them begins the seven days again, and
letting any device in ends the request. When the time comes, the cloud's program for the account is ended and its chats,
files, sign-ins, notes and workspace are deleted first; only when they are gone does the device that asked get in. Whoever
has your mailbox can therefore take an abandoned account's place, but not see what was in it.

**Deleting the account** from the app removes its rows, chats, files and workspace from the server within seconds. The
nightly backups still hold it until they run out (seven days on the server; longer elsewhere if the operator keeps
copies for longer), and so does the copy of the account database that an update of its schema leaves beside it for
fourteen days. An account that nobody finished setting up, and that was never used, is deleted after a week.

**Limits.** New accounts, sign-ins, codes, stored bytes and items, writes, messages, running cores and memory are all
limited, per account and for the whole server. New accounts can chat in the cloud but not run commands there until the
operator allows it; they also get less room, and their program on the server runs only while they use it. Nothing new is
stored when the disk is nearly full, so the accounts already there go on working. The limits by address have a price:
many people behind one address share some of them.

**The server's log** names accounts by their random id, and no notes, sign-ins, mail addresses or error texts that could
hold one.

**The server.** HTTPS only, through Caddy with certificates from Let's Encrypt; packages at exactly the versions and
hashes of `uv.lock`; the services sandboxed by systemd; the account cores can't see the server's keys or the account
database; no access to private networks or the cloud metadata service; security updates every day. SQLite keeps the
accounts, with strict tables, foreign keys, one transaction for each change, and numbered schema versions. It suits
this size (thousands of accounts on one machine) and is easy to back up as a consistent whole; another database would be
right for several machines, not before.

## Compared with published guidance

Read in December 2026.

| Document | Meets | Doesn't, and why |
|---|---|---|
| [NIST SP 800-63B-4](https://pages.nist.gov/800-63-4/sp800-63b.html), passwords | at least 10 characters where 8 are asked for beside a second factor; up to 1024; no rules about kinds of characters and no forced changes; a blocklist of common passwords, the service's and the account's name; Unicode brought to NFC; salted Argon2id with a secret kept elsewhere; after 100 wrong tries in a row an unknown device gets only a few a day | the blocklist is a few thousand common passwords, not a list of leaked ones |
| The same, other ways | an authenticator code works once; passkeys are phishing-resistant and always ask for the fingerprint, face or PIN | NIST doesn't accept a code sent by **e-mail** as an authenticator, because a mailbox is often protected by a password alone. We offer it because people asked for it and because it opens nothing by itself: a device of yours still has to say yes. A passkey is the stronger choice |
| The same, sessions | tokens are random, short-lived (15 minutes), renewed with the device's key, and revocable | a device stays signed in for up to a year while it is used, longer than the 30 days NIST recommends at its lowest level. The session is bound to a key in the device's key store, and signing every device in again each month would mostly teach people to click through |
| [OWASP cheat sheets](https://cheatsheetseries.owasp.org/): password storage, authentication, session management, cryptographic storage | Argon2id well above the suggested minimum (64 MiB, 3 passes, 4 lanes); the same answer and the same work at sign-in whether an account exists or not (making an account does say when a name is taken; a mail address never); tokens stored as hashes; authenticated encryption; keys apart from the data | the account secret (password pepper, mail address hashes) can't be changed without everyone setting their password again |
| [RFC 8252](https://www.rfc-editor.org/rfc/rfc8252) (apps signing in through the browser) | the system browser and never a view inside the app; the way back is a loopback address with a changing port, or the app's own link | our app link is `alice://`, which another Android app could claim. What it carries is useless without the device key that began the sign-in. An app that both began a sign-in of its own and caught the way back would have that key: it would be signed in as a device that waits for approval, or have made a new, empty account, and could open nothing of yours |
| [RFC 7636](https://www.rfc-editor.org/rfc/rfc7636) (PKCE), [RFC 9700](https://www.rfc-editor.org/rfc/rfc9700) (OAuth security) | code flow with S256, exact redirect address, state and nonce, the ID token's signature, issuer, audience and time checked, smallest scopes | the sign-in between our own app and server isn't OAuth. It gives the same protection with a signature by the device's key instead of a code verifier |
| [WebAuthn](https://www.w3.org/TR/webauthn-3/) | checked by py_webauthn: challenge used once, origin and relying party id, user verification required, signature counter | attestation isn't asked for, so we don't know which maker's authenticator it is; passkeys belong to the server's name and stop working if that changes |

Cryptography comes from [pyca/cryptography](https://cryptography.io), py_webauthn and PyJWT on computers and the server,
from the platform and Tink on Android, and from age for the backups. How the pieces are put together (what is signed, what
is bound to what) is our own design, and that is where a second pair of eyes would help most.

## Not there yet

* The cores of different accounts run as one Unix user. A core runs only ALICE's own code, and what a chat runs is in the
  account's container under another user, but a hole in a core would reach other accounts' folders. A user of its own for
  each account is the next step.
* The cloud part of the data (chats, attached files, the memory notes the cloud uses) is protected by file permissions on
  the server and by encryption in the backups, not by encryption on the server's disk beyond what the host provides.
* Nobody but the operator sees the server's security log; there is no alarm for unusual sign-ins beyond what the devices
  show.
* The image of the cloud workspaces installs its packages at build time without the lock file.
* A device that joins without the QR code trusts the server's word for the account's device list the first time.
* No outside audit. This version was reviewed inside the project, apart from writing it.
