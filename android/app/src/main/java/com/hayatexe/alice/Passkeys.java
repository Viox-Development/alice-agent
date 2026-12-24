package com.hayatexe.alice;

import android.app.Activity;

import androidx.credentials.CreateCredentialResponse;
import androidx.credentials.CreatePublicKeyCredentialRequest;
import androidx.credentials.CreatePublicKeyCredentialResponse;
import androidx.credentials.Credential;
import androidx.credentials.CredentialManager;
import androidx.credentials.CredentialManagerCallback;
import androidx.credentials.GetCredentialRequest;
import androidx.credentials.GetCredentialResponse;
import androidx.credentials.GetPublicKeyCredentialOption;
import androidx.credentials.PublicKeyCredential;
import androidx.credentials.exceptions.CreateCredentialException;
import androidx.credentials.exceptions.GetCredentialException;

import java.util.Collections;
import java.util.concurrent.Executor;
import java.util.function.Consumer;

/**
 * This phone's passkeys through Android's Credential Manager (#1054): it shows the system's own sheet, asks for the
 * fingerprint, face or screen lock, and gives back what the server checks (AccountClient.passkeyQuestion and after). The
 * private key never reaches the app. Below Android 14 it works through Google Play services. Whatever goes wrong comes
 * back as a PasskeyEnd: mostly the page in the browser is then the way, as before.
 */
final class Passkeys {
    private Passkeys() {}

    /** Make a new passkey. question: the server's creation options. */
    static void make(Activity a, String question, Executor on, Consumer<String> made, Consumer<PasskeyEnd> ended) {
        try {
            CredentialManager.create(a).createCredentialAsync(a,
                    new CreatePublicKeyCredentialRequest(question, null, false, null, false, false), null, on,
                    new CredentialManagerCallback<CreateCredentialResponse, CreateCredentialException>() {
                        @Override
                        public void onResult(CreateCredentialResponse r) {
                            if (r instanceof CreatePublicKeyCredentialResponse) {
                                made.accept(((CreatePublicKeyCredentialResponse) r).getRegistrationResponseJson());
                            } else ended.accept(PasskeyEnd.BROWSER);
                        }

                        @Override
                        public void onError(CreateCredentialException e) { ended.accept(PasskeyEnd.of(e)); }
                    });
        } catch (RuntimeException e) {  // a question it can't read, or a phone whose Credential Manager is broken
            ended.accept(PasskeyEnd.BROWSER);
        }
    }

    /** Answer the server with one the phone has. onlyHere: end at once, with nothing shown, when it has none; otherwise
     *  Android may offer one from another phone. */
    static void use(Activity a, String question, boolean onlyHere, Executor on, Consumer<String> used, Consumer<PasskeyEnd> ended) {
        try {
            GetPublicKeyCredentialOption option = new GetPublicKeyCredentialOption(question, null, Collections.emptySet());
            CredentialManager.create(a).getCredentialAsync(a,
                    new GetCredentialRequest(Collections.singletonList(option), null, false, null, onlyHere), null, on,
                    new CredentialManagerCallback<GetCredentialResponse, GetCredentialException>() {
                        @Override
                        public void onResult(GetCredentialResponse r) {
                            Credential c = r.getCredential();
                            if (c instanceof PublicKeyCredential) {
                                used.accept(((PublicKeyCredential) c).getAuthenticationResponseJson());
                            } else ended.accept(PasskeyEnd.BROWSER);
                        }

                        @Override
                        public void onError(GetCredentialException e) { ended.accept(PasskeyEnd.of(e)); }
                    });
        } catch (RuntimeException e) {
            ended.accept(PasskeyEnd.BROWSER);
        }
    }
}
