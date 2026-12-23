# black-box installer for Windows. No admin rights needed.
#
#   powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/onetrickpony1/black-box/main/install.ps1 | iex"
#
# What it does:
#   1. installs uv (https://docs.astral.sh/uv/) if missing: it manages Python for black-box
#   2. installs the newest black-box in its own isolated environment, with its own Python if needed
#   3. puts the black-box command on your PATH
# Run it again to update. Uninstall: uv tool uninstall black-box

# "Continue": Windows PowerShell turns harmless messages from programs into errors under "Stop";
# every step checks $LASTEXITCODE instead
$ErrorActionPreference = "Continue"
$Source = if ($env:BLACK_BOX_SOURCE) { $env:BLACK_BOX_SOURCE } else { "git+https://github.com/onetrickpony1/black-box" }
$Python = if ($env:BLACK_BOX_PYTHON) { $env:BLACK_BOX_PYTHON } else { "3.12" }

function Say($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
# throw, not exit: when run with "irm ... | iex", exit would close the user's PowerShell window
function Fail($msg) { Write-Host "`nblack-box installer: $msg" -ForegroundColor Red; throw "black-box was not installed" }

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Fail "needs git: it keeps the history of your data folder. Install it from https://git-scm.com and run this again"
}

$uv = Get-Command uv -ErrorAction SilentlyContinue
if ($uv) { $UV = $uv.Source }
else {
    $cands = @()
    if ($env:UV_INSTALL_DIR) { $cands += (Join-Path $env:UV_INSTALL_DIR "uv.exe"); $cands += (Join-Path $env:UV_INSTALL_DIR "bin\uv.exe") }
    $cands += (Join-Path $env:USERPROFILE ".local\bin\uv.exe")
    $UV = $cands | Where-Object { Test-Path $_ } | Select-Object -First 1
    if (-not $UV) {
        Say "Installing uv (Python manager, from astral.sh)"
        try { Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression }
        catch { Fail "could not download uv: $($_.Exception.Message)" }
        $UV = $cands | Where-Object { Test-Path $_ } | Select-Object -First 1
    }
    if (-not $UV) { Fail "uv was installed but can't be found; open a new window and run this again" }
}

Say "Installing black-box from $Source (Python $Python is downloaded if needed)"
& $UV tool install --force --reinstall-package black-box --python $Python $Source
if ($LASTEXITCODE -ne 0) { Fail "installing black-box failed (see above)" }

try { & $UV tool update-shell 2>&1 | Out-Null } catch { }
$Bin = (& $UV tool dir --bin).Trim()
$Exe = Join-Path $Bin "black-box.exe"
if (-not (Test-Path $Exe)) { Fail "black-box was installed but $Exe is missing" }
& $Exe --help | Out-Null
if ($LASTEXITCODE -ne 0) { Fail "black-box was installed but doesn't start" }

Say "Done: black-box is in $Bin"
if (-not (($env:Path -split ";") -contains $Bin)) {
    Write-Host "Open a NEW terminal window so the command is found (it is in $Bin)."
}
if (-not (Get-Command claude -ErrorAction SilentlyContinue)) {
    Write-Host "`nClaude Code (claude) was not found. Install it and sign in before using black-box."
}
Write-Host ""
Write-Host "Next:   black-box init"
Write-Host "Guide:  https://github.com/onetrickpony1/black-box#quick-start"
