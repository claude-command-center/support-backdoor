---
name: onepassword
description: Read a specific secret from 1Password with the op CLI (service account or human sign-in) on the cmdpost box.
---
# 1Password on a cmdpost box
- Preferred: a 1Password service account with read access to ONE vault for this client, token given
  by the human for the session (`export OP_SERVICE_ACCOUNT_TOKEN=...` inside a single command).
- Use `op read "op://vault/item/field"` inline (`$(op read ...)`); never print, log or store secrets.
