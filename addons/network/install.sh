#!/bin/sh
set -eu
apt-get update -qq && apt-get install -y -qq nmap mtr-tiny tcpdump iperf3 traceroute whois snmp arp-scan >/dev/null
rm -rf /var/lib/apt/lists/*
