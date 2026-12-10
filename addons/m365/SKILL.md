---
name: m365
description: Administer Microsoft 365 (Entra users/groups, sign-in policies, Intune devices, Exchange Online) with PowerShell 7 and the Microsoft Graph / ExchangeOnlineManagement modules on the cmdpost box.
---
# Microsoft 365 on a cmdpost box
- Run PowerShell with `pwsh -NoLogo -Command '...'` (one command per call; state does not persist).
- Graph: `Connect-MgGraph -UseDeviceCode -TenantId <tenant> -Scopes <least scopes needed>`; Exchange:
  `Connect-ExchangeOnline -Device`. Send the human the code; they approve with Microsoft Authenticator.
- Token caches are wiped when the cmdpost session ends.
- When something has no cmdlet or API, use the shared browser after the human signs in to the portal.
- Read first. Before changing users, licences, groups, conditional access, mail flow or devices, show
  the exact command and wait for an explicit OK.
