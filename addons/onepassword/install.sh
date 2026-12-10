#!/bin/sh
set -eu
curl -fsSL https://downloads.1password.com/linux/keys/1password.asc | gpg --dearmor -o /usr/share/keyrings/1password.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/1password.gpg] https://downloads.1password.com/linux/debian/$(dpkg --print-architecture) stable main" > /etc/apt/sources.list.d/1password.list
apt-get update -qq && apt-get install -y -qq 1password-cli >/dev/null && rm -rf /var/lib/apt/lists/*
op --version
