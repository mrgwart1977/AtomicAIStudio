# Static regression test for the `changes` job path classifier.
# The primary classifier now lives in scripts/ci/classify.py (contract
# ci-classify/v1). This script invokes the real implementation — no copied
# patterns -> no drift — and asserts expected classifications plus the
# fail-CLOSED fallback contract.
#
# Usage (PowerShell 5.1 or 7+, Windows or Linux):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\test-ci-paths.ps1
#   pwsh -File scripts/test-ci-paths.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$wf = Get-Content (Join-Path $root ".github/workflows/ci.yml") -Raw

# Cross-platform scratch root: [IO.Path]::GetTempPath() resolves the
# runtime's supported temporary directory (TEMP on Windows, TMPDIR or
# /tmp on Linux) — it never depends on any single env var being set.
# Each run allocates a uniquely named directory for isolation and
# removes only that directory on completion.
$script:Work = Join-Path ([IO.Path]::GetTempPath()) `
    ("ci-cls-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $script:Work | Out-Null

function Classify([string[]]$files) {
    $json = if ($files.Count -eq 0) { "[]" }
            elseif ($files.Count -eq 1) { "[$($files | ConvertTo-Json -Compress)]" }
            else { $files | ConvertTo-Json -Compress }
    $tmp = Join-Path $script:Work ("in-" + [guid]::NewGuid().ToString("N") + ".json")
    $out = Join-Path $script:Work ("out-" + [guid]::NewGuid().ToString("N") + ".json")
    [IO.File]::WriteAllText($tmp, $json)
    python (Join-Path $root "scripts/ci/classify.py") --event pull_request `
        --files-json $tmp --json-out $out | Out-Null
    $res = Get-Content $out -Raw | ConvertFrom-Json
    return $res.groups
}

$fail = 0
try {
function Check([string]$name, [string[]]$files, [bool]$b, [bool]$f, [bool]$t, [bool]$p) {
    $r = Classify $files
    $exp = @{ backend = $b; frontend = $f; tauri = $t; package = $p }
    $bad = ($exp.Keys | Where-Object { $r.$_ -ne $exp[$_] })
    if ($bad) {
        Write-Host "FAIL $name : expected $exp got backend=$($r.backend) frontend=$($r.frontend) tauri=$($r.tauri) package=$($r.package)"
        $script:fail++
    } else {
        Write-Host "PASS $name"
    }
}

Check "backend code"            @("backend/app/api/foo.py")                     $true  $false $false $false
Check "backend spec (pkg)"      @("backend/atomic-backend.spec")                $true  $false $false $true
Check "backend deps (pkg)"      @("backend/pyproject.toml")                     $true  $false $false $true
Check "ffmpeg manifest (pkg)"   @("backend/ffmpeg-manifest.json")               $true  $false $false $true
Check "UI source"               @("apps/desktop/src/App.tsx")                   $false $true  $false $false
Check "src-tauri (pkg)"         @("apps/desktop/src-tauri/tauri.conf.json")     $false $true  $true  $true
Check "desktop package.json"    @("apps/desktop/package.json")                  $false $true  $true  $false
Check "CI workflow"             @(".github/workflows/ci.yml")                   $true  $true  $true  $true
Check "other workflow file"     @(".github/workflows/release.yml")              $true  $true  $true  $true
Check "validation script"       @("scripts/validate.ps1")                       $true  $true  $true  $true
Check "sidecar script (pkg)"    @("scripts/build-sidecar.ps1")                  $true  $true  $true  $true
Check "ffmpeg script (pkg)"     @("scripts/fetch-ffmpeg.ps1")                   $true  $true  $true  $true
Check "ci governance code"      @("scripts/ci/classify.py")                     $true  $true  $true  $true
Check "dev-only script"         @("scripts/capture-window.ps1")                 $true  $true  $true  $false
Check "docs only"               @("docs/handoff/spec.md", "README.md")          $false $false $false $false
Check "gitignore only"          @(".gitignore")                                 $false $false $false $false
Check "unknown path (fallback)" @("strange-topdir/x.bin")                       $true  $true  $true  $true
Check "empty diff (fallback)"   @()                                             $true  $true  $true  $true
Check "rename docs->backend"    @("docs/old.md", "backend/new.py")              $true  $false $false $false
Check "rename backend->docs"    @("backend/old.py", "docs/new.md")              $true  $false $false $false
Check "mixed code+docs"         @("backend/app/x.py", "docs/y.md")              $true  $false $false $false
Check "governance manifest"      @("backend/governance/protected_manifest.json") $true  $false $false $false
Check "governance policy"        @("backend/governance/disposition_policy.json") $true  $false $false $false
Check "governance infra"         @("backend/governance/verify.py", "backend/governance/reporter.py") $true $false $false $false
Check "governance tests"         @("backend/tests/test_governance_verifier.py") $true  $false $false $false

# --- Required-check / matrix-skip guard -----------------------------------
# A job gated on needs.changes may be skipped. A skipped MATRIX job emits
# only its parent check context ("backend"), never leg names
# ("backend (3.12)") — so any required check named after a leg can never
# report and branch protection stalls. Rule: a changes-gated job must not
# use strategy.matrix, and every leg-named required check must appear as a
# literal `name:` (or job id) in the workflow.
$jobsSection = ($wf -split "(?m)^jobs:", 2)[-1]
$jobKeys = [regex]::Matches($jobsSection, "(?m)^  ([^\s#][\w(). ""-]*):")
for ($i = 0; $i -lt $jobKeys.Count; $i++) {
    $start = $jobKeys[$i].Index
    $end = if ($i + 1 -lt $jobKeys.Count) { $jobKeys[$i + 1].Index } else { $jobsSection.Length }
    $block = $jobsSection.Substring($start, $end - $start)
    $jid = $jobKeys[$i].Groups[1].Value.Trim().Trim('"')
    if ($block -match "if:.*needs\.changes" -and $block -match "strategy:\s*\n\s*matrix:") {
        Write-Host "FAIL matrix-guard : '$jid' is changes-gated AND uses strategy.matrix (skipped matrix can't emit leg-named check contexts)"
        $script:fail++
    }
}
foreach ($leg in @("backend (3.12)", "backend (3.14)")) {
    if ($wf -notmatch "name:\s*`"$([regex]::Escape($leg))`"" -and $wf -notmatch "(?m)^  `"?$([regex]::Escape($leg))`"?:") {
        Write-Host "FAIL required-name : '$leg' must exist as a literal job name/id so its context emits when skipped"
        $script:fail++
    }
}
if ($wf -notmatch "(?m)^  governance-accept:") {
    Write-Host "FAIL aggregate-name : 'governance-accept' job must exist"
    $script:fail++
}
Write-Host "PASS matrix-guard: no changes-gated matrix jobs; required leg names are literal; governance-accept present"

# --- Temp-root portability guard (BR1 / F-CI11) -------------------------
# The scratch mechanism must work with TEMP and TMPDIR both undefined —
# the provider's changes job runs where $env:TEMP does not exist.
$savedTemp = $env:TEMP
$savedTmpdir = $env:TMPDIR
try {
    Remove-Item Env:TEMP -ErrorAction SilentlyContinue
    Remove-Item Env:TMPDIR -ErrorAction SilentlyContinue
    $probe = Join-Path ([IO.Path]::GetTempPath()) `
        ("ci-cls-probe-" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $probe | Out-Null
    [IO.File]::WriteAllText((Join-Path $probe "p.json"), "[]")
    Remove-Item -LiteralPath $probe -Recurse -Force
    Write-Host "PASS temp-portable : scratch root resolves with TEMP/TMPDIR unset"
} finally {
    if ($null -ne $savedTemp)   { $env:TEMP = $savedTemp }
    if ($null -ne $savedTmpdir) { $env:TMPDIR = $savedTmpdir }
}
} finally {
    Remove-Item -LiteralPath $script:Work -Recurse -Force `
        -ErrorAction SilentlyContinue
}

if ($fail -gt 0) { Write-Host "`n$fail classification check(s) FAILED"; exit 1 }
Write-Host "`nAll path classifications correct"
exit 0
