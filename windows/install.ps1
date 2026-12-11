<#
.SYNOPSIS
  Install a cmdpost box on Windows, inside WSL2 or a small Ubuntu VM (Multipass / Hyper-V).

.EXAMPLE
  # Run in an elevated PowerShell:
  irm https://github.com/claude-command-center/support-backdoor/releases/latest/download/install.ps1 -OutFile install.ps1
  .\install.ps1 -Mode wsl -- --name cmdpost-acme --admins you@company.com --ts-key tskey-auth-...
  .\install.ps1 -Mode vm  -- --name cmdpost-acme --admins you@company.com --ts-key tskey-auth-...

  Everything after -- is passed to install.sh unchanged (see install.sh --help).

.NOTES
  wsl: lightest option. Uses (or installs) the Ubuntu-24.04 distro, enables systemd, installs Docker
       inside it and keeps WSL running at logon with a hidden scheduled task.
  vm:  stronger isolation from the Windows host. Uses Multipass (Hyper-V) with 2 vCPU / 4 GB / 20 GB.
#>
param(
  [ValidateSet('wsl', 'vm')] [string] $Mode = 'wsl',
  [string] $Repo = 'claude-command-center/support-backdoor',
  [string] $Version = 'latest',
  [string] $Distro = 'Ubuntu-24.04',
  [string] $VmName = 'cmdpost',
  [Parameter(ValueFromRemainingArguments = $true)] [string[]] $InstallArgs
)
$ErrorActionPreference = 'Stop'

function Assert-Admin {
  $id = [Security.Principal.WindowsIdentity]::GetCurrent()
  if (-not ([Security.Principal.WindowsPrincipal]$id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run this from an elevated PowerShell (Run as administrator).'
  }
}

function Get-InstallUrl {
  if ($Version -eq 'latest') { "https://github.com/$Repo/releases/latest/download/install.sh" }
  else { "https://github.com/$Repo/releases/download/$Version/install.sh" }
}

function Quote-Sh([string[]] $a) {
  ($a | Where-Object { $_ -ne '--' } | ForEach-Object { "'" + ($_ -replace "'", "'\''") + "'" }) -join ' '
}

Assert-Admin
$url = Get-InstallUrl
$extra = Quote-Sh $InstallArgs
if ($Version -ne 'latest') { $extra = "--version '$Version' $extra" }
$extra = "--repo '$Repo' $extra"

if ($Mode -eq 'wsl') {
  Write-Host '==> WSL2' -ForegroundColor Cyan
  $list = (wsl.exe -l -q 2>$null) -replace "`0", '' | Where-Object { $_ }
  if (-not ($list -contains $Distro)) {
    Write-Host "Installing $Distro (a reboot may be required the first time WSL is enabled)..."
    wsl.exe --install -d $Distro --no-launch
    if ($LASTEXITCODE -ne 0) { throw "wsl --install failed ($LASTEXITCODE). Reboot and run this script again." }
    wsl.exe -d $Distro -u root -- true
  }
  # systemd is required for Docker inside WSL
  wsl.exe -d $Distro -u root -- sh -c "grep -q '^systemd=true' /etc/wsl.conf 2>/dev/null || printf '[boot]\nsystemd=true\n' >> /etc/wsl.conf"
  wsl.exe --terminate $Distro | Out-Null
  Start-Sleep -Seconds 3

  Write-Host '==> Running install.sh inside WSL' -ForegroundColor Cyan
  wsl.exe -d $Distro -u root -- sh -c "curl -fsSL '$url' -o /tmp/cmdpost-install.sh && sh /tmp/cmdpost-install.sh $extra; rc=`$?; rm -f /tmp/cmdpost-install.sh; exit `$rc"
  if ($LASTEXITCODE -ne 0) { throw "install.sh failed ($LASTEXITCODE)" }

  # Keep WSL (and the box) running after logon, hidden.
  $action = New-ScheduledTaskAction -Execute 'wsl.exe' -Argument "-d $Distro --exec /bin/sleep infinity"
  $trigger = New-ScheduledTaskTrigger -AtLogOn
  $settings = New-ScheduledTaskSettingsSet -Hidden -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero)
  Register-ScheduledTask -TaskName 'cmdpost keepalive' -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
  Start-ScheduledTask -TaskName 'cmdpost keepalive'
  Write-Host "Done. Manage it with: wsl -d $Distro -u root -- cmdpost status" -ForegroundColor Green
  Write-Host "Sign Claude in once with: wsl -d $Distro -u root -- cmdpost login"
}
else {
  Write-Host '==> Small VM with Multipass (Hyper-V)' -ForegroundColor Cyan
  if (-not (Get-Command multipass -ErrorAction SilentlyContinue)) {
    Write-Host 'Installing Multipass with winget...'
    winget install -e --id Canonical.Multipass --accept-package-agreements --accept-source-agreements
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
  }
  # cloud-init runs the installer on first boot. The file holds the auth key, so it is deleted right after.
  $ci = Join-Path $env:TEMP "cmdpost-cloud-init-$([guid]::NewGuid()).yaml"
  @"
#cloud-config
package_update: true
runcmd:
  - [ sh, -c, "curl -fsSL '$url' -o /tmp/i.sh && sh /tmp/i.sh $($extra -replace '"','\"') > /var/log/cmdpost-install.log 2>&1; rm -f /tmp/i.sh" ]
"@ | Set-Content -Path $ci -Encoding ascii
  try {
    multipass launch 24.04 --name $VmName --cpus 2 --memory 4G --disk 20G --cloud-init $ci --timeout 1800
  }
  finally { Remove-Item $ci -Force -ErrorAction SilentlyContinue }
  multipass set local.privileged-mounts=false 2>$null
  Write-Host 'Install log:' -ForegroundColor Cyan
  multipass exec $VmName -- sudo tail -n 25 /var/log/cmdpost-install.log
  Write-Host "Done. Manage it with: multipass exec $VmName -- sudo cmdpost status" -ForegroundColor Green
  Write-Host "Sign Claude in once with: multipass exec $VmName -- sudo cmdpost login"
  # Start the VM when Windows boots.
  $mp = (Get-Command multipass).Source
  $action = New-ScheduledTaskAction -Execute $mp -Argument "start $VmName"
  $trigger = New-ScheduledTaskTrigger -AtStartup
  $principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -RunLevel Highest
  Register-ScheduledTask -TaskName 'cmdpost vm start' -Action $action -Trigger $trigger -Principal $principal -Force | Out-Null
}
