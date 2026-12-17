"""End-to-end encrypted sync between the user's devices and the account's server (#1050 steps 7 to 9, #1054 step 4).

Everything goes through the account's two vaults (alice/account/vault.py), so the server stores only ciphertext:

* chats.py   - the PC's chat list (titles, host, status), in the DEVICES vault: the server can't read it.

items.py has the plumbing the parts share (compressed, chunked items over a VaultIO) and pc.py the PC's periodic job.
"""
