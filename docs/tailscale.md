# Tailscale setup

1. **Tag owners.** In the policy file, let your admins own the tag:
   ```json
   "tagOwners": { "tag:cmdpost": ["group:techs"] }
   ```
2. **ACLs.** Only techs reach the box, and only on the published ports:
   ```json
   { "action": "accept", "src": ["group:techs"], "dst": ["tag:cmdpost:443,8443"] }
   ```
   Add no rule that gives `tag:cmdpost` access to anything else on the tailnet. It reaches the
   client's LAN through the host, not through the tailnet.
3. **Auth key.** Settings → Keys → Generate auth key: single-use, pre-approved, tags `tag:cmdpost`, with a short
   expiry. Pass it with `--ts-key`. `cmdpost up` deletes it from `.env` after the box joins.
4. **Identity provider.** Sign in to Tailscale with your Microsoft Entra / Google SSO, so MFA (for example
   Microsoft Authenticator) protects every warden action.
5. **HTTPS.** Enable MagicDNS and HTTPS certificates for the tailnet (DNS page), so `tailscale serve` can
   publish `https://<box>.<tailnet>.ts.net`.

The warden trusts the `Tailscale-User-Login` header, which `tailscale serve` sets for the user who makes the
request. Requests from tagged devices carry no user identity, so a tagged device cannot open sessions.
