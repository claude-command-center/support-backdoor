#!/bin/sh
set -eu
. /etc/os-release
curl -fsSL "https://packages.microsoft.com/config/debian/${VERSION_ID}/packages-microsoft-prod.deb" -o /tmp/msprod.deb
dpkg -i /tmp/msprod.deb && rm -f /tmp/msprod.deb
apt-get update -qq && apt-get install -y -qq powershell >/dev/null && rm -rf /var/lib/apt/lists/*
pwsh -NoLogo -NoProfile -Command '
  Set-PSRepository PSGallery -InstallationPolicy Trusted
  foreach ($m in "Microsoft.Graph.Authentication","Microsoft.Graph.Users","Microsoft.Graph.Groups",
                 "Microsoft.Graph.Identity.SignIns","Microsoft.Graph.Identity.DirectoryManagement",
                 "Microsoft.Graph.DeviceManagement","ExchangeOnlineManagement") {
    Install-Module $m -Scope AllUsers -Force -AllowClobber
  }'
