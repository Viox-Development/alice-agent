<#
Deploy or update the ALICE server from this PC (#1050 step 12).

Copies scripts/deploy_oracle.sh to the server and runs it there as a background systemd unit with its output in a
log file, then follows the log with short calls, so a slow step (apt, pip, the certificate) never leaves an ssh
session hanging. The server must be reachable as an ssh alias with passwordless sudo.

  scripts/deploy_oracle.ps1 [-Server alice-oracle] [-Ref main] [-PublicHost alice.example.com] [-Email you@x]
                             [-MaxAccounts 50] [-Web] [-Site C:\path\to\site]

Where Windows doesn't run scripts yet: powershell -ExecutionPolicy Bypass -File scripts\deploy_oracle.ps1 ...

-PublicHost is needed only the first time or to change the name; the server keeps it. -MaxAccounts sets how many
accounts the server takes; without it the setting stays as it is. -Web turns ALICE in the browser on, at /lumiere of that
name; it stays on. -Site sends the folder of the public site (build.py, fetch.py, site.toml), which the server builds.
#>
param(
    [string]$Server = "alice-oracle",
    [string]$Ref = "main",
    [string]$PublicHost = "",
    [string]$Email = "",
    [int]$MaxAccounts = 0,
    [switch]$Web,
    [string]$Site = "",
    [int]$TimeoutMinutes = 45
)
$ErrorActionPreference = "Stop"
$script = Join-Path $PSScriptRoot "deploy_oracle.sh"
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$unit = "alice-deploy-$stamp"
$log = "/var/log/alice-deploy-$stamp.log"

function Remote([string]$cmd) {
    # -n: no stdin, so nothing on the server can wait for input
    $out = & ssh -n -o BatchMode=yes -o ConnectTimeout=20 -o ServerAliveInterval=15 $Server $cmd
    if ($LASTEXITCODE -ne 0) { throw "ssh failed ($LASTEXITCODE): $cmd" }
    return $out
}

$siteFile = ""
if ($Site) {
    foreach ($name in "build.py", "fetch.py", "site.toml") {
        if (-not (Test-Path -LiteralPath (Join-Path $Site $name) -PathType Leaf)) { throw "-Site: there is no $name in $Site" }
    }
    # Windows' own tar: another one on the PATH (Git's) takes C: for the name of a machine.
    $tar = Join-Path $env:SystemRoot "System32\tar.exe"
    if (-not (Test-Path -LiteralPath $tar)) { throw "-Site needs $tar (Windows 10 1803 or newer)" }
    $siteFile = "alice-site-$stamp.tar.gz"
    $pack = Join-Path ([IO.Path]::GetTempPath()) $siteFile
    $from = (Resolve-Path -LiteralPath $Site).ProviderPath.TrimEnd("\")
    try {
        & $tar -czf $pack --exclude .git --exclude __pycache__ -C $from .
        if ($LASTEXITCODE -ne 0) { throw "the site's folder could not be packed" }
        & scp -q -o BatchMode=yes $pack "${Server}:$siteFile"
        if ($LASTEXITCODE -ne 0) { throw "scp failed" }
    } finally {
        if (Test-Path -LiteralPath $pack) { Remove-Item -LiteralPath $pack }
    }
    Remote "sudo install -m 0600 -o root -g root $siteFile /root/$siteFile && rm -f $siteFile" | Out-Null
}

# Into the login's own folder, not /tmp, where another user of the server could get at it before root runs it.
& scp -q -o BatchMode=yes $script "${Server}:alice-deploy.sh"
if ($LASTEXITCODE -ne 0) { throw "scp failed" }
$opts = "--ref '$Ref'"
if ($PublicHost) { $opts += " --host '$PublicHost'" }
if ($Email) { $opts += " --email '$Email'" }
if ($MaxAccounts -gt 0) { $opts += " --max-accounts $MaxAccounts" }
if ($Web) { $opts += " --web" }
if ($siteFile) { $opts += " --site /root/$siteFile" }
Remote "sudo install -m 0700 -o root -g root alice-deploy.sh /root/alice-deploy.sh && rm -f alice-deploy.sh && sudo systemd-run --unit=$unit --collect --property=StandardInput=null --property=StandardOutput=append:$log --property=StandardError=append:$log --property=RuntimeMaxSec=$($TimeoutMinutes*60) --property=TimeoutStopSec=300 bash /root/alice-deploy.sh $opts" | Out-Null
Write-Host "deploy started on ${Server}: unit $unit, log $log"

$shown = 0
$missed = 0
$deadline = (Get-Date).AddMinutes($TimeoutMinutes + 1)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 5
    # The deploy goes on without this connection: one that drops for a moment is no failed deploy.
    try {
        $state = (Remote "systemctl show -p ActiveState --value $unit 2>/dev/null || echo gone") -join ""
        $lines = @(Remote "sudo cat $log 2>/dev/null || true")
        $missed = 0
    } catch {
        $missed++
        if ($missed -ge 12) { throw "lost the connection; the deploy goes on by itself: ssh $Server sudo cat $log" }
        continue
    }
    if ($lines.Count -gt $shown) { $lines[$shown..($lines.Count - 1)] | ForEach-Object { Write-Host $_ }; $shown = $lines.Count }
    if ($state -notin @("active", "activating", "reloading")) {
        $result = (Remote "sudo journalctl -u $unit -n 5 --no-pager -o cat 2>/dev/null | tail -n 3") -join "`n"
        if ($lines -match "== .* done at ") { Write-Host "deploy finished"; exit 0 }
        Write-Host $result
        throw "deploy failed (unit $unit is $state); full log: ssh $Server sudo cat $log"
    }
}
throw "deploy still running after $TimeoutMinutes min; follow it with: ssh $Server sudo tail -f $log"
