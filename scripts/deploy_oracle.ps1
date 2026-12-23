<#
Deploy or update the ALICE server from this PC (#1050 step 12).

Copies scripts/deploy_oracle.sh to the server and runs it there as a background systemd unit with its output in a
log file, then follows the log with short calls, so a slow step (apt, pip, the certificate) never leaves an ssh
session hanging. The server must be reachable as an ssh alias with passwordless sudo.

  scripts/deploy_oracle.ps1 [-Server alice-oracle] [-Ref main] [-PublicHost alice.example.com] [-Email you@x]
                             [-MaxAccounts 50] [-WebHost app.example.com]

Where Windows doesn't run scripts yet: powershell -ExecutionPolicy Bypass -File scripts\deploy_oracle.ps1 ...

-PublicHost is needed only the first time or to change the name; the server keeps it. -MaxAccounts sets how many
accounts the server takes; without it the setting stays as it is. -WebHost turns ALICE in the browser on, at that name.
#>
param(
    [string]$Server = "alice-oracle",
    [string]$Ref = "main",
    [string]$PublicHost = "",
    [string]$Email = "",
    [int]$MaxAccounts = 0,
    [string]$WebHost = "",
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

# Into the login's own folder, not /tmp, where another user of the server could get at it before root runs it.
& scp -q -o BatchMode=yes $script "${Server}:alice-deploy.sh"
if ($LASTEXITCODE -ne 0) { throw "scp failed" }
$opts = "--ref '$Ref'"
if ($PublicHost) { $opts += " --host '$PublicHost'" }
if ($Email) { $opts += " --email '$Email'" }
if ($MaxAccounts -gt 0) { $opts += " --max-accounts $MaxAccounts" }
if ($WebHost) { $opts += " --web-host '$WebHost'" }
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
