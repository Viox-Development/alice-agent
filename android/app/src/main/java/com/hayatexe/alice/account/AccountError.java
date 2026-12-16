package com.hayatexe.alice.account;

/** A check failed (a signature, a sealed box, the device log) or the account server said no. Never says which part
 * of a check was wrong. status: the server's HTTP status when the server answered, else 0. */
public class AccountError extends Exception {
    public final int status;

    public AccountError(String message) { this(message, 0); }

    public AccountError(String message, int status) {
        super(message);
        this.status = status;
    }
}
