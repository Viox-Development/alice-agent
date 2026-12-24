package com.hayatexe.alice;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import androidx.credentials.exceptions.CreateCredentialCancellationException;
import androidx.credentials.exceptions.CreateCredentialInterruptedException;
import androidx.credentials.exceptions.CreateCredentialNoCreateOptionException;
import androidx.credentials.exceptions.CreateCredentialProviderConfigurationException;
import androidx.credentials.exceptions.CreateCredentialUnknownException;
import androidx.credentials.exceptions.GetCredentialCancellationException;
import androidx.credentials.exceptions.GetCredentialInterruptedException;
import androidx.credentials.exceptions.GetCredentialProviderConfigurationException;
import androidx.credentials.exceptions.GetCredentialUnsupportedException;
import androidx.credentials.exceptions.NoCredentialException;
import androidx.credentials.exceptions.domerrors.InvalidStateError;
import androidx.credentials.exceptions.domerrors.SecurityError;
import androidx.credentials.exceptions.publickeycredential.CreatePublicKeyCredentialDomException;
import androidx.credentials.exceptions.publickeycredential.GetPublicKeyCredentialDomException;

import com.hayatexe.alice.account.AccountError;

import org.junit.Test;

/** What the screen does after a passkey attempt that brought none (AccountActivity). */
public class PasskeyEndTest {
    @Test
    public void closingTheSheetOpensNothingElse() {
        assertEquals(PasskeyEnd.STOPPED, PasskeyEnd.of(new CreateCredentialCancellationException("x")));
        assertEquals(PasskeyEnd.STOPPED, PasskeyEnd.of(new CreateCredentialInterruptedException("x")));
        assertEquals(PasskeyEnd.STOPPED, PasskeyEnd.of(new GetCredentialCancellationException("x")));
        assertEquals(PasskeyEnd.STOPPED, PasskeyEnd.of(new GetCredentialInterruptedException("x")));
    }

    @Test
    public void aPhoneThatHasOneSaysSo() {
        assertEquals(PasskeyEnd.THERE, PasskeyEnd.of(new CreatePublicKeyCredentialDomException(new InvalidStateError(), "x")));
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new GetPublicKeyCredentialDomException(new InvalidStateError(), "x")));
    }

    @Test
    public void withoutAProviderOrAPasskeyTheBrowserIsTheWay() {
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new CreateCredentialProviderConfigurationException("x")));
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new CreateCredentialNoCreateOptionException("x")));
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new CreateCredentialUnknownException("x")));
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new GetCredentialProviderConfigurationException("x")));
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new GetCredentialUnsupportedException("x")));
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new NoCredentialException("x")));
        // the app isn't in the server's assetlinks.json
        assertEquals(PasskeyEnd.BROWSER, PasskeyEnd.of(new CreatePublicKeyCredentialDomException(new SecurityError(), "x")));
    }

    @Test
    public void ofTheServersErrorsOnlyARefusedPasskeyLeadsToTheBrowser() {
        assertTrue(PasskeyEnd.browser(new AccountError("x", 401, "passkey")));
        assertFalse(PasskeyEnd.browser(new AccountError("x", 0, "unreachable")));
        assertFalse(PasskeyEnd.browser(new AccountError("x", 429, "limit")));
        assertFalse(PasskeyEnd.browser(new AccountError("x", 403, "confirm")));
        assertFalse(PasskeyEnd.browser(new IllegalStateException("x")));
    }
}
