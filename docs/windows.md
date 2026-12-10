# Windows hosts

`windows/install.ps1` (elevated PowerShell) has two modes:

| | `-Mode wsl` | `-Mode vm` |
|---|---|---|
| What | Ubuntu 24.04 in WSL2 with systemd, Docker inside | Ubuntu 24.04 VM with Multipass (Hyper-V): 2 vCPU, 4 GB, 20 GB |
| Isolation | shares the Windows kernel VM with other WSL distros | its own VM |
| Cost | lightest | ~4 GB RAM reserved |
| Starts with Windows | scheduled task "cmdpost keepalive" at logon | scheduled task "cmdpost vm start" at boot |
| Manage | `wsl -d Ubuntu-24.04 -u root -- cmdpost status` | `multipass exec cmdpost -- sudo cmdpost status` |

Choose per client. Use WSL when the PC is a workstation that someone logs into every day. Use the VM when it is a
server or you want the box separated from the Windows host. Both reach the LAN through the host's NAT.

Note that WSL's keepalive needs a user session. On a server with nobody logged in, use the VM.
