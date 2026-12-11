# Architecture

| Service | Network | Purpose |
|---|---|---|
| `tailscale` | shares the browser netns | The only way in. Uses `tailscale serve` to publish :443 (noVNC through the warden gate) and :8443 (warden) over HTTPS on the tailnet. Runs in userspace mode, with no `NET_ADMIN`. |
| `browser` | edge (.2) + agent (.2), owns the netns | Xvnc (TigerVNC, localhost, resizable by the viewer) + Chromium + phone mode (narrow screen → Android UA + touch over CDP) + websockify/noVNC (edge address :6080, reached only by the warden gate). A `socat` relay exposes CDP **only** on the agent-network address. Chromium runs only during a session, with a fresh profile in tmpfs. |
| `warden` | edge (.3) + agent (.3) | Session gate, SSH CA, SSH key vault and audit log. Its human API listens only on the edge network and accepts requests only from the tailscale proxy, with a `Tailscale-User-Login` that is in `CMDPOST_ADMINS`. Its agent API listens only on the agent network. |
| `claude` | agent (.4) | Claude Code + `claude remote-control` in tmux, Playwright MCP (CDP), helpers `cmdpost-session` / `cmdpost-ssh`, audit hooks in managed settings, and add-ons. |

The `edge` network is `internal` (no internet). Claude is not on it, so it cannot reach the
warden's human API or forge the identity header. Docker's bridge isolation also blocks traffic between
networks.

## Session lifecycle
1. Claude needs credentials, so it runs `cmdpost-session request "<why>"`. The request appears on the warden page.
2. An admin taps **Start session** (identity comes from Tailscale, which can enforce SSO and MFA such as
   Microsoft Authenticator). The warden writes `session.json` to a tmpfs volume that the browser and Claude
   can only read.
3. The browser starts Chromium with an empty profile. The human signs in over noVNC, and Claude continues
   on the same pages through CDP.
4. While the session is active, `cmdpost-ssh` gets a certificate from the warden, valid until the session ends.
5. When the session expires or someone taps **End now**, Chromium is killed and its profile deleted, the
   certificates expire on their own, and the Claude container deletes its SSH key and the login caches
   listed by each add-on (`wipe.txt`).

## Host access and the SSH vault
- **`/share`**: a host folder (`CMDPOST_SHARE_DIR`, default `share/` next to `.env`) mounted read-write in the
  Claude container. `cmdpost put` / `cmdpost get` copy files in and out. Nothing else of the host is mounted.
- **The host over SSH**: `cmdpost trust-host <user>` makes the host's sshd trust the box CA and adds `<user>` to the
  allowed principals. Claude reaches it as `host.cmdpost` (Docker's host gateway) with a session certificate, so it
  works only during a session and every certificate is audited.
- **Vault**: `cmdpost absorb-ssh` (host, can strip passphrases interactively) or `cmdpost-vault absorb` (Claude: from
  `/share` or from a host over SSH) send private keys, ssh config and known_hosts to the warden, which keeps the keys in
  `/data/vault` (mounted only there, unencrypted at rest like the CA key). While a session is active the warden runs
  `ssh-agent` with them (lifetime = time left) behind a relay socket in the `sshagent` volume, mounted read-only in the
  Claude container (`SSH_AUTH_SOCK`). The relay refuses connections when no session is open and audits each use.
  Claude receives only public keys, the ssh config (IdentityFile rewritten to the `.pub`, macOS-only options dropped)
  and known_hosts. Admins can remove keys on the warden page or with `cmdpost vault remove`.
- Through `cmdpost-vault absorb`, key bytes pass through the Claude container in memory on the way to the warden (never
  written to its disk). For keys Claude must never touch, use `cmdpost absorb-ssh` on the host.

## Threat model
**Protected:**
- Nothing is exposed to the internet. Access requires being on the tailnet, passing the ACLs and being an admin login.
- Browser logins and SSH access exist only during a session started by a human and are bounded in time.
- Claude cannot open sessions itself and never sees the passwords the human types.
- The audit log lives in a volume that only the warden mounts.

**Not protected (by design or for now):**
- While a session is active, Claude acts with the access the human gave it. Use least-privileged accounts and
  approve changes in the chat.
- The Claude container is controlled by the agent: the wipe of add-on caches there is best effort.
  The browser profile and SSH certificate expiry are enforced outside it.
- Chromium runs with `--no-sandbox` by default (the container is the sandbox). Set
  `CMDPOST_BROWSER_NO_SANDBOX=0` if your Docker seccomp profile allows Chrome's sandbox.
- noVNC has no password. Port 443 goes through the warden gate, which checks the Tailscale identity
  against `CMDPOST_ADMINS` and requires an active session (the same check as the warden page), and
  audits who opened the browser. The WebSocket is cut when the session ends.
- The Claude login (`cmdpost login`) persists until `cmdpost logout`, so the box stays reachable from the app.
  Revoke it from your Claude organisation if the box is lost.
