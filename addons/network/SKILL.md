---
name: network
description: Diagnose the client's LAN from the cmdpost box (discovery, latency, ports, SNMP, packet capture).
---
# Network toolbox
- Scan only the client's own ranges, gently (`nmap -sn`, then `-sT --top-ports 100` on specific hosts).
- tcpdump and arp-scan need capabilities the container does not have by default; say so instead of
  trying to escalate.
