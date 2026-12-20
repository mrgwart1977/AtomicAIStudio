# EXACT reproduction of maintained smoke semantics (ci.yml lines 725-753)
# Differences: paths parametrized; em-dashes in messages replaced by ASCII
# '--' (PS 5.1 ANSI-read); backend err/out harvested to $WorkDir for external
# diagnostic retention. catch{} swallow preserved verbatim.
param([Parameter(Mandatory=$true)][string]$Exe,
      [Parameter(Mandatory=$true)][string]$WorkDir,
      [int]$Port = 8899)
$ErrorActionPreference = "Stop"
$d = New-Item -ItemType Directory -Force "$WorkDir\data"
$err = "$WorkDir\err.log"
$p = Start-Process $Exe `
  -ArgumentList "--port $Port --token smoketok --data-dir `"$d`"" `
  -PassThru -RedirectStandardError $err -RedirectStandardOutput "$WorkDir\out.log"
$ok = $false
for ($i = 0; $i -lt 90 -and -not $p.HasExited; $i++) {
    try {
        $h = Invoke-RestMethod "http://127.0.0.1:$Port/health" -TimeoutSec 3
        if ($h) { $ok = $true; break }
    } catch { Start-Sleep -Seconds 1 }
}
$compat = $false
if ($ok) {
    try {
        $r = Invoke-RestMethod "http://127.0.0.1:$Port/api/compatibility" `
          -Headers @{ 'X-Atomic-Token' = 'smoketok' } -TimeoutSec 15
        if ($r.models.Count -gt 0) { $compat = $true }
    } catch {}
}
Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
if (-not $ok) {
    Write-Output "----- frozen backend stderr -----"
    Get-Content $err -Tail 50 -ErrorAction SilentlyContinue
    throw "frozen backend failed its /health check -- see stderr above"
}
if (-not $compat) {
    throw "frozen backend healthy but /api/compatibility empty -- adapter registry incomplete"
}
Write-Output "SMOKE-PASS"
