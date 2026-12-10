---
name: bitwarden
description: Fetch a specific secret from the client's Bitwarden vault on demand (bw CLI) on the cmdpost box.
---
# Bitwarden on a cmdpost box
- The HUMAN unlocks: ask them to run `cmdpost shell` → `bw login` / `bw unlock` themselves, or to give
  you a session key valid only for this session. Never ask for the master password.
- Fetch only the item the task needs (`bw get password <id>`), pass it straight to the command that
  uses it, never print it, log it or write it to files. Data is wiped when the session ends.
