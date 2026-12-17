"""End-to-end encrypted sync between the user's devices and the account's server (#1050 steps 7 to 9, #1054 step 4).

Everything goes through the account's two vaults (alice/account/vault.py), so the server stores only ciphertext:

* chats.py   - the PC's chat list (titles, host, status), in the DEVICES vault: the server can't read it;
* memory.py  - the beyin vault (ALICE_HOME/kasa), in the CLOUD vault: the server reads it to run cloud chats;
* logins.py  - the provider logins (CLIProxyAPI auth files), in the CLOUD vault or, when the user keeps one on devices
               only, the DEVICES vault; and the .env keys the user marks for the cloud.

items.py has the plumbing the parts share (compressed, chunked items over a VaultIO), pc.py the PC's periodic job and
server.py the server's side, which runs in the account API process (serve.start_sync): only it holds the server's
device keys.
"""
