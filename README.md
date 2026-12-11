# cmdpost

**One command turns a machine on a client's network into a command post you control from the Claude app.**

cmdpost installs a small Docker stack that is reachable **only over your Tailscale tailnet**:

- **Claude Code as a remote environment.** `claude remote-control` runs in a container, so the box
  shows up as a session in the Claude app or on claude.ai/code. You work there by voice or text from your phone.
- **A secure shared browser.** Chromium on a virtual display. You see it through noVNC over HTTPS on
  the tailnet, and Claude drives the **same** browser through Playwright (CDP). You sign in yourself
  (SSO, Microsoft Authenticator…) and hand over to Claude for portals that have no API: firewalls,
  Entra, backup and RMM consoles.
- **Sessions that expire.** Only a tailnet admin can open a session, from the warden page. It lasts at most
  `CMDPOST_TTL_HOURS` (4 h by default). When it ends, the browser profile is deleted, SSH certificates
  expire and add-on login caches are wiped.
- **Short-lived SSH.** A per-box SSH CA issues certificates that are valid only while a session is
  open. You never copy SSH keys around.
- **Files and the host itself.** Drop files for Claude with `cmdpost put` (it sees them in `/share`), and
  `cmdpost trust-host <user>` lets Claude SSH into the machine the box runs on, with the same session certificates.
- **An SSH key vault.** `cmdpost absorb-ssh` (or asking Claude to absorb them) moves existing SSH keys, ssh config
  and known_hosts into the warden. Claude can use the keys through an ssh-agent only during a session and never reads them.
- **An audit trail.** Every prompt, every tool call, session event and certificate is logged by a
  container that Claude cannot write to.
- **Add-ons.** `cmdpost add aws m365 network` adds CLIs and skills for the context of each client.

```
phone ── Tailscale ──▶ :443  noVNC  ─┐
                      :8443 warden ─┤  (sessions: start / end, max 4 h)
Claude app ── Anthropic ──▶ claude remote-control ──CDP──▶ the same Chromium
                                   └── SSH certs, audit ──▶ warden
```

## Install

Linux (Debian/Ubuntu/Fedora/…), WSL2 or a small VM, as root:

```sh
curl -fsSL https://github.com/claude-command-center/support-backdoor/releases/latest/download/install.sh \
  | sudo sh -s -- --name cmdpost-acme --admins you@company.com --ts-key tskey-auth-XXXX
cmdpost login            # once: sign Claude in with your organisation's account
```

Windows (elevated PowerShell): pick WSL2 or a VM.

```powershell
irm https://github.com/claude-command-center/support-backdoor/releases/latest/download/install.ps1 -OutFile install.ps1
.\install.ps1 -Mode wsl -- --name cmdpost-acme --admins you@company.com --ts-key tskey-auth-XXXX
```

To pin a release, use `--version v0.1.1 --sha256 <hash of the .tar.gz in SHA256SUMS>`.

### Before you start
1. **Tailscale.** Create an auth key that is **tagged** (`tag:cmdpost`), pre-approved and single-use. Add ACLs
   so only your admins reach `tag:cmdpost` on ports 443 and 8443. See [docs/tailscale.md](docs/tailscale.md).
2. **Claude.** Use an account of your Claude organisation (Team/Enterprise) so org settings and policies apply.
   Remote Control needs a subscription.
3. **Docker networks.** The stack uses `172.29.10.0/24` and `172.29.20.0/24`. If those subnets clash with the client's LAN,
   change `CMDPOST_EDGE_PREFIX` and `CMDPOST_AGENT_PREFIX`.

## Daily use
1. In the Claude app, open the session named after the box (for example `cmdpost-acme`) and ask for what you need.
2. If Claude needs a login, it asks you for a session and gives you the warden link. Tap **Start session**,
   open the browser and sign in, then tell Claude "done".
3. Walk away. The session closes itself at the end of its time, or you tap **End now**.

## Commands
| | |
|---|---|
| `cmdpost status` | services, tailnet, Claude login, session, add-ons |
| `cmdpost url` | warden and browser URLs |
| `cmdpost session start [h] \| stop` | open/close a session from the host |
| `cmdpost addons` / `add` / `remove` | manage add-ons (rebuilds the Claude container) |
| `cmdpost ssh-ca` | CA public key + how a target host trusts it |
| `cmdpost put <file>` / `get [name]` | hand files to Claude (`/share`) / take what it left there |
| `cmdpost trust-host [user]` | let Claude SSH into this machine as `user` (session certificate) |
| `cmdpost absorb-ssh [path] [--remove]` | move SSH keys, config and known_hosts into the warden vault (default `~/.ssh`) |
| `cmdpost vault [list\|remove N]` | keys held by the warden |
| `cmdpost audit -n 100` | recent audit events |
| `cmdpost update [vX.Y.Z]` | update, keeps `.env` and data |
| `cmdpost uninstall [--wipe]` | stop, or remove everything |

## Add-ons
`aws`, `azure`, `m365`, `github`, `kubernetes`, `terraform`, `bitwarden`, `onepassword`, `network`.
To write your own, see [docs/addons.md](docs/addons.md). Client-specific add-ons belong in your private repo, not here.

## Documentation
- [Architecture and security model](docs/architecture.md)
- [Tailscale setup](docs/tailscale.md)
- [Add-ons](docs/addons.md)
- [Windows](docs/windows.md)
- [Security policy](SECURITY.md)

## What does not belong in this repo
This repository is generic on purpose. Keep the following in a **private** repo or secret manager per client:
`.env` files, tailnet names, IPs, hostnames, ACLs, auth keys, tokens, and client-specific add-ons or notes.

MIT licensed.
