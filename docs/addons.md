# Add-ons

An add-on is a folder in `addons/<name>/`:

| File | Required | What it does |
|---|---|---|
| `addon.yml` | yes | `name:` and `description:` (shown by `cmdpost addons`) |
| `install.sh` | yes | Runs as root at **image build time** on Debian bookworm (node:22 image). Pin versions where you can. |
| `SKILL.md` | no | A Claude Code skill copied to `~/.claude/skills/<name>/`: how to sign in, what to read first, what needs an OK. |
| `wipe.txt` | no | Paths relative to `$HOME`, deleted when a session ends (login caches, tokens). |
| `mcp.json` | no | `{ "<server>": { "type": "stdio", "command": "...", "args": [...] } }`, merged into Claude's MCP servers. |

Guidelines:
- Sign-ins use device code or a browser flow approved by the human. Never ask for passwords or long-lived keys.
- Every token cache goes in `wipe.txt`.
- The skill says what is read-only and what needs an explicit OK before it runs.
- Generic add-ons go in this repo. Client-specific ones (an ERP's API, internal hostnames) go in the client's private repo:
  copy them into `addons/` on that box before `cmdpost add`.
