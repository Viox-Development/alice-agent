package com.hayatexe.alice;

import androidx.credentials.exceptions.CreateCredentialCancellationException;
import androidx.credentials.exceptions.CreateCredentialInterruptedException;
import androidx.credentials.exceptions.GetCredentialCancellationException;
import androidx.credentials.exceptions.GetCredentialInterruptedException;
import androidx.credentials.exceptions.domerrors.InvalidStateError;
import androidx.credentials.exceptions.publickeycredential.CreatePublicKeyCredentialDomException;

import com.hayatexe.alice.account.AccountError;

/** What a passkey attempt that brought no passkey means for the screen. No Android in it: PasskeyEndTest runs it. */
enum PasskeyEnd {
    /** The user closed the sheet, or something came in between. Nothing else opens unasked. */
    STOPPED,
    /** The phone has a passkey for this account already (the server's excludeCredentials). */
    THERE,
    /** Not on this phone: no Credential Manager, no provider, no passkey, a server the app isn't linked to. The page in the
     *  browser does the same job. */
    BROWSER;

    static PasskeyEnd of(Exception e) {
        if (e instanceof CreateCredentialCancellationException || e instanceof GetCredentialCancellationException
                || e instanceof CreateCredentialInterruptedException || e instanceof GetCredentialInterruptedException) return STOPPED;
        if (e instanceof CreatePublicKeyCredentialDomException
                && ((CreatePublicKeyCredentialDomException) e).getDomError() instanceof InvalidStateError) return THERE;
        return BROWSER;
    }

    /** Is the browser page the way on after this error from the account server? Not when the phone has no connection or the
     *  server asks for patience: the page would say the same. */
    static boolean browser(Exception e) { return e instanceof AccountError && "passkey".equals(((AccountError) e).code); }
}
