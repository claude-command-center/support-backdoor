---
name: azure
description: Manage the client's Azure subscriptions and Entra ID with the Azure CLI (az) from the cmdpost box. Use for Azure resources, Entra users/groups/apps, Key Vault, networking.
---
# Azure on a cmdpost box
- Sign in with `az login --use-device-code --tenant <tenant>`; send the human the code and URL, they
  approve it with Microsoft Authenticator. Never ask for passwords or client secrets.
- `~/.azure` is wiped when the cmdpost session ends.
- For Entra objects use `az ad ...` or `az rest --method GET --url https://graph.microsoft.com/v1.0/...`.
- Read first. Before changing identity (users, groups, roles, conditional access, app secrets) or
  network rules, show the exact command and wait for an explicit OK.
