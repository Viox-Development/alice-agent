package com.hayatexe.alice.account;

import static com.hayatexe.alice.account.AccountCrypto.ascii;
import static com.hayatexe.alice.account.AccountCrypto.framed;
import static com.hayatexe.alice.account.AccountCrypto.u32;
import static com.hayatexe.alice.account.AccountCrypto.utf8;

import java.util.Arrays;
import java.util.Collections;
import java.util.List;

/**
 * The keys of the account's two encrypted vaults (alice/account/vault.py), for what the phone does with them: make them
 * for a new account, wrap them for a device it lets in, and open them with the recovery key. The phone keeps no vault
 * key: it fetches its wrapped copies when it needs them. The "devices" vault is never wrapped for the server.
 */
final class Vault {
    static final List<String> VAULTS = Collections.unmodifiableList(Arrays.asList("devices", "cloud"));
    static final String SERVER = "server";  // the server's id as a holder, and its kind

    private Vault() {}

    /** One generation of a vault's key. Never printed. */
    static final class Key {
        final String vault;
        final int generation;
        final byte[] key;

        Key(String vault, int generation, byte[] key) throws AccountError {
            if (!VAULTS.contains(vault) || generation < 1) throw new AccountError("Unknown vault.");
            this.vault = vault;
            this.generation = generation;
            this.key = AccountCrypto.key32(key);
        }

        /** What this phone remembers of the key, to notice another one in its place (client._key_digest). */
        String digest() {
            return AccountCrypto.hex(AccountCrypto.sha256(AccountCrypto.concat(ascii("ALICE-account-v1 vault-key-pin\0"), key)));
        }
    }

    static boolean mayHold(String vault, String kind) { return vault.equals("cloud") || !kind.equals(SERVER); }

    static Key newKey(String vault) throws AccountError { return new Key(vault, 1, AccountCrypto.random(32)); }

    private static byte[] label(String account, String vault, int generation) {
        return utf8("vault " + vault + " generation " + generation + " of " + account);
    }

    static byte[] wrapFor(Key key, String account, AccountCrypto.PublicKeys device, String kind) throws AccountError {
        if (!mayHold(key.vault, kind)) throw new AccountError("The server never gets the devices vault.");
        return AccountCrypto.seal(device, key.key, "key-wrap", label(account, key.vault, key.generation));
    }

    static Key unwrap(AccountCrypto.DeviceKeys keys, String account, String vault, int generation, byte[] wrapped)
            throws AccountError {
        return new Key(vault, generation, keys.open(wrapped, "key-wrap", label(account, vault, generation)));
    }

    /** What the device that wrapped a vault key signs, context "vault-wrap" (vault.wrap_message). */
    static byte[] wrapMessage(String account, String vault, int generation, String holder, byte[] wrapped) {
        return framed(utf8(account), utf8(vault), u32(generation), utf8(holder), wrapped);
    }

    static byte[] recoveryWrap(Key key, String account, byte[] recovery) throws AccountError {
        return AccountCrypto.encrypt(AccountCrypto.recoveryWrapKey(recovery), key.key, "vault-recovery",
                label(account, key.vault, key.generation));
    }

    static Key recoveryUnwrap(byte[] recovery, String account, String vault, int generation, byte[] wrapped)
            throws AccountError {
        return new Key(vault, generation, AccountCrypto.decrypt(AccountCrypto.recoveryWrapKey(recovery), wrapped,
                "vault-recovery", label(account, vault, generation)));
    }

    /** What proves to the server that a device has the recovery key; it opens nothing (vault.recovery_verifier). */
    static byte[] recoveryVerifier(byte[] recovery) throws AccountError {
        return AccountCrypto.derive(recovery, ascii("ALICE-account-v1 recovery-verifier"), 32);
    }
}
