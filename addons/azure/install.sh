#!/bin/sh
set -eu
curl -fsSL https://aka.ms/InstallAzureCLIDeb -o /tmp/az.sh && bash /tmp/az.sh >/dev/null && rm -f /tmp/az.sh
az version --output none
