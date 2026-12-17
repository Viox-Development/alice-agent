/* Same-origin WebAuthn adapter for AliceAccount.AccountClient. Use from a user gesture on the RP's HTTPS page. */
(function (root) {
  "use strict";
  const prefix = "/v1/passkeys";
  class Passkeys {
    constructor(client) { this.client = client; }

    async _ceremony(create) {
      const client = this.client;
      if (!root.isSecureContext || root.location.protocol !== "https:" || new URL(client.url).origin !== root.location.origin) {
        throw new Error("Passkeys require the account server's HTTPS origin.");
      }
      const path = prefix + (create ? "/register" : "/login");
      const device = create ? {} : { device: client.keys.public.toDict(), device_name: client.name, kind: client.kind };
      if (!create) await client.serverKeys();
      const post = (step, fields) => client._request("POST", path + step, { ...device, ...fields }, { auth: create });
      const { publicKey } = await post("/begin", {});
      if ((create ? publicKey.rp.id : publicKey.rpId) !== root.location.hostname) throw new Error("Wrong passkey RP.");
      const pk = root.PublicKeyCredential;
      const result = create
        ? await root.navigator.credentials.create({ publicKey: pk.parseCreationOptionsFromJSON(publicKey) })
        : await root.navigator.credentials.get({ publicKey: pk.parseRequestOptionsFromJSON(publicKey) });
      const answer = await post("/finish", { challenge: publicKey.challenge, credential: result.toJSON() });
      return create ? answer.id : client._acceptSignIn(answer);
    }

    signIn() { return this._ceremony(false); }
    register() { return this._ceremony(true); }
    async list() { return (await this.client._request("GET", prefix)).passkeys; }
    remove(id) { return this.client._request("POST", prefix + "/remove", { id }); }
  }
  root.AlicePasskeys = Passkeys;
})(globalThis);
