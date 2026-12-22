package com.hayatexe.alice.account;

/** A check failed (a signature, a sealed box, the device log) or the account server said no. Never says which part
 * of a check was wrong. status: the server's HTTP status when the server answered, else 0. code: what kind of refusal,
 * where the app does something about it or says it in its own words ("unreachable", "old", "confirm", "full"...). */
public class AccountError extends Exception {
    public final int status;
    public final String code;

    public AccountError(String message) { this(message, 0, ""); }

    public AccountError(String message, int status) { this(message, status, ""); }

    public AccountError(String message, int status, String code) {
        super(message);
        this.status = status;
        this.code = code;
    }
}
