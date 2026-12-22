# Hertzon setup: creates .venv next to this script and installs Hertzon with all dependencies.
# Started automatically by Hertzon.exe on first run; can also be run by hand. Python and the packages come
# from uv (uv\uv.exe) and uv.lock, see below.
# -Offline <folder>: the folder offline of an offline package (packaging/build_offline.sh) with Python 3.13, the
# packages of uv.lock and SPARTA; the installer passes it when it finds that folder next to itself. Nothing is
# downloaded then.
param([string]$Offline = '')
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$Host.UI.RawUI.WindowTitle = 'Hertzon setup'
# everything shown in this window also goes to setup.log next to this script, so a failed setup can be
# diagnosed after the window is closed (the installer's error message points to it)
$log = Join-Path $PSScriptRoot 'setup.log'
# the log of the previous run is kept: a failed run followed by a successful one must not lose the error
try { if (Test-Path -LiteralPath $log) { Move-Item -LiteralPath $log (Join-Path $PSScriptRoot 'setup.prev.log') -Force } } catch {}
try { Start-Transcript -LiteralPath $log -Force | Out-Null } catch {}

# Python 3.13 and the packages come from uv (shipped in uv\uv.exe, version in packaging\uv.txt): it installs
# its own Python 3.13 into .python next to this script and the exact package versions of uv.lock into .venv.
# Nothing depends on a Python installed on the computer, and a new release of some package cannot break an
# installation. Everything stays inside this folder: settings of a uv the user has (uv.toml, UV_* variables,
# an activated virtual environment) are not used.
$uv = Join-Path $PSScriptRoot 'uv\uv.exe'
$pyDir = Join-Path $PSScriptRoot '.python'
$venvDir = Join-Path $PSScriptRoot '.venv'
Get-ChildItem Env: | Where-Object { $_.Name -like 'UV_*' } | ForEach-Object { Remove-Item -LiteralPath "Env:$($_.Name)" }
Remove-Item Env:VIRTUAL_ENV -ErrorAction SilentlyContinue
Remove-Item Env:CONDA_PREFIX -ErrorAction SilentlyContinue
$env:UV_NO_CONFIG = '1'
$env:UV_PYTHON_INSTALL_DIR = $pyDir
$env:UV_PYTHON_PREFERENCE = 'only-managed'
$env:UV_PROJECT_ENVIRONMENT = $venvDir
$env:UV_HTTP_TIMEOUT = '120'
if ($Offline -and -not (Test-Path -LiteralPath (Join-Path $Offline 'requirements.txt'))) {
    Write-Host "No offline package in $Offline (requirements.txt missing); installing from the internet." -ForegroundColor Yellow
    $Offline = ''
}
# uv's switches for an offline package: only the wheels of offline\wheels, never the internet
$offlineArgs = @()
if ($Offline) { $offlineArgs = @('--offline', '--no-index', '--find-links', (Join-Path $Offline 'wheels')) }

# a copy of the repository (no installer) has no uv\uv.exe: the release of packaging\uv.txt is downloaded and
# checked against its SHA-256 there
function Get-Uv {
    $spec = Join-Path $PSScriptRoot 'packaging\uv.txt'
    if (-not (Test-Path -LiteralPath $spec)) { throw "uv is missing ($uv): install Hertzon again with its installer." }
    $lines = Get-Content -LiteralPath $spec
    $ver = (($lines | Where-Object { $_ -match '^version\s' }) -split '\s+')[1]
    $file = 'uv-x86_64-pc-windows-msvc.zip'
    $sum = (($lines | Where-Object { $_ -match ('^' + [regex]::Escape($file) + '\s') }) -split '\s+')[1]
    $zip = Join-Path $env:TEMP "hertzon-$file"
    Write-Host "Downloading uv $ver ..."
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/astral-sh/uv/releases/download/$ver/$file" -OutFile $zip
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $zip).Hash -ne $sum.ToUpper()) { Remove-Item -LiteralPath $zip; throw "uv download does not match its SHA-256 ($file)" }
    $tmp = Join-Path $env:TEMP 'hertzon-uv'
    if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force }
    Expand-Archive -LiteralPath $zip -DestinationPath $tmp
    New-Item -ItemType Directory -Force (Split-Path $uv) | Out-Null
    Copy-Item -LiteralPath (Join-Path $tmp 'uv.exe') -Destination $uv
    Remove-Item -LiteralPath $tmp, $zip -Recurse -Force -ErrorAction SilentlyContinue
}

# .venv made by uv from the Python in .python (pyvenv.cfg names the folder of its base Python). Installations up
# to 0.4.13 made .venv with a Python of the computer (python.org, winget); they are set up again once.
function Test-UvVenv {
    $cfg = Join-Path $venvDir 'pyvenv.cfg'
    if (-not (Test-Path -LiteralPath $cfg)) { return $false }
    $base = (Get-Content -LiteralPath $cfg | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1)
    if (-not $base) { return $false }
    $base = ($base -replace '^\s*home\s*=\s*', '').Trim()
    $root = $pyDir.TrimEnd('\') + '\'
    return $base.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) -and (Test-Path -LiteralPath (Join-Path $venvDir 'Scripts\python.exe'))
}

# Hertzon.exe runs Python inside its own process and reads the Python version from "version = 3.13.x" in
# pyvenv.cfg (as python -m venv writes it); uv writes it as "version_info", so the line is added
function Add-VenvVersion {
    $cfg = Join-Path $venvDir 'pyvenv.cfg'
    $lines = @(Get-Content -LiteralPath $cfg)
    if ($lines | Where-Object { $_ -match '^\s*version\s*=' }) { return }
    $v = ($lines | Where-Object { $_ -match '^\s*version_info\s*=' } | Select-Object -First 1) -replace '^\s*version_info\s*=\s*', ''
    if ($v) { Add-Content -LiteralPath $cfg -Value "version = $($v.Trim())" -Encoding ascii }
}

# Hertzon processes that run from this folder (the window, the remote server 'hertzon.remote serve', the
# MCP server started by an AI app, solver workers) keep files of .venv open; the installation then fails to update them.
# One WMI query for all processes, with a time limit: a query per process made the setup window stay empty
# for minutes on a computer with many processes, and a hanging WMI service must not stop the setup.
function Get-ProcessTable {
    $t = @{}
    try {
        foreach ($w in @(Get-CimInstance Win32_Process -OperationTimeoutSec 20 -ErrorAction Stop)) { $t[[int]$w.ProcessId] = $w }
    } catch {}
    return $t
}

function Get-HertzonProcesses {
    $root = (Resolve-Path -LiteralPath $PSScriptRoot).Path.TrimEnd('\') + '\'
    $table = Get-ProcessTable
    # this script and the process that started it do not count: Hertzon.exe runs it on the first start and
    # waits for it, the installer runs it at the end of an installation. The processes further up do count:
    # an update started from Hertzon (Help > Check for Updates) has that Hertzon as the installer's parent,
    # and when it is still running, it has to be closed like any other Hertzon window.
    $own = @{}
    $own[[int]$PID] = $true
    $me = $table[[int]$PID]
    if ($me -and $me.ParentProcessId) { $own[[int]$me.ParentProcessId] = $true }
    Get-Process -ErrorAction SilentlyContinue | Where-Object {
        -not $own.ContainsKey($_.Id) -and (Test-UsesFolder $_ $root $table)
    }
}

# started from this folder, or a Python that has files of this folder loaded: .venv\Scripts\python.exe is
# only a small redirector that starts the base Python (in .python; up to 0.4.13 outside this folder) as a child process with the
# packages of .venv. Stopping the redirector alone leaves that child running with the files of .venv in use,
# until the computer is restarted.
function Test-UsesFolder($p, [string]$root, $table) {
    if ($p.Path -and $p.Path.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    if ($p.ProcessName -notmatch '^pythonw?(\d|\.|$)') { return $false }
    # its parent is the redirector .venv\Scripts\python.exe (or another process from this folder)
    $w = $table[[int]$p.Id]
    if ($w -and $w.ParentProcessId) {
        $pw = $table[[int]$w.ParentProcessId]
        if ($pw -and $pw.ExecutablePath -and $pw.ExecutablePath.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { return $true }
    }
    try {
        foreach ($m in $p.Modules) {
            if ($m.FileName -and $m.FileName.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) { return $true }
        }
    } catch {}
    return $false
}

function Get-CommandLine($p) {
    try { (Get-CimInstance Win32_Process -Filter "ProcessId = $($p.Id)" -OperationTimeoutSec 10 -ErrorAction Stop).CommandLine } catch { $null }
}

function Show-HertzonProcesses($procs) {
    foreach ($p in $procs) {
        $cmd = Get-CommandLine $p
        Write-Host ("  {0,6}  {1}" -f $p.Id, $(if ($cmd) { $cmd } else { $p.Path }))
    }
}

# a Hertzon window (Hertzon.exe, or pythonw -m hertzon): it may hold unsaved work, so it is never stopped
# without asking; everything else (MCP server, remote service, solver processes, Qt helper processes) has no
# window of its own and is restarted when it is needed again
function Test-HertzonWindow($p) {
    if ($p.ProcessName -ieq 'Hertzon') { return $true }
    $cmd = Get-CommandLine $p
    return [bool]($cmd -and $cmd -match '\s-m\s+hertzon(\s|"|$)')
}

# a Hertzon that is closing (an update started from Hertzon) or solver processes that are being aborted
# need a moment: wait for them instead of asking at once, and say so (the window stayed empty before)
function Wait-HertzonGone([int]$seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    $shown = @{}
    while ($true) {
        $procs = @(Get-HertzonProcesses)
        if (-not $procs) { return }
        $new = @($procs | Where-Object { -not $shown.ContainsKey($_.Id) })
        if ($new) {
            Write-Host 'Waiting for these Hertzon processes to end:'
            Show-HertzonProcesses $new
            foreach ($p in $new) { $shown[$p.Id] = $true }
        }
        if ((Get-Date) -ge $end) { return }
        Start-Sleep -Seconds 1
    }
}

# Hertzon processes from this folder keep files of .venv in use (uv cannot replace them). Before the
# installation the setup says which ones run and that they will be closed; after Enter they are stopped.
# The release check (CI) runs unattended and does not ask.
function Stop-HertzonProcesses {
    $procs = @(Get-HertzonProcesses)
    if (-not $procs) { return }
    Write-Host ''
    Write-Host 'ATTENTION: all Hertzon processes from this folder will be closed for the update:' -ForegroundColor Yellow
    Show-HertzonProcesses $procs
    if (@($procs | Where-Object { Test-HertzonWindow $_ })) {
        Write-Host 'A Hertzon window is open: save your work there first, unsaved changes are lost.' -ForegroundColor Yellow
    }
    if (-not $env:CI) { $null = Read-Host 'Press Enter to close them' }
    Write-Host 'Closing the Hertzon processes ...'
    @(Get-HertzonProcesses) | Stop-Process -Force -ErrorAction SilentlyContinue
    # until Windows has released their files
    $end = (Get-Date).AddSeconds(10)
    while (@(Get-HertzonProcesses) -and (Get-Date) -lt $end) { Start-Sleep -Seconds 1 }
}

# uv's download cache goes next to .venv instead of %LOCALAPPDATA%\uv\cache: Qt, VTK and the solver packages
# fill several GB there, which breaks small roaming profiles (#377). The cache serves the retries below within
# this run and is deleted at the end; an update downloads only the packages whose version changed.
$uvCache = Join-Path $PSScriptRoot '.uv-cache'
$env:UV_CACHE_DIR = $uvCache

function Remove-UvCache {
    foreach ($c in @($uvCache, (Join-Path $PSScriptRoot '.pip-cache'))) {
        try { if (Test-Path -LiteralPath $c) { Remove-Item -LiteralPath $c -Recurse -Force -ErrorAction Stop } } catch {}
    }
}

try {
    $venvPy = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
    Write-Host 'Checking for running Hertzon processes ...'
    # a Hertzon that is closing (an update started from Hertzon) needs a moment
    Wait-HertzonGone 10
    Stop-HertzonProcesses
    if (-not (Test-Path -LiteralPath $uv)) { Get-Uv }
    $sparta = $false
    if ((Test-Path -LiteralPath $venvDir) -and -not (Test-UvVenv)) {
        # set up again once: from now on Python and every package version come from this installation
        Write-Host ''
        Write-Host 'This update sets up the Python environment of Hertzon once again, with its own Python 3.13 and' -ForegroundColor Yellow
        Write-Host 'fixed package versions (about 1 GB download, a few minutes). Later updates only download what' -ForegroundColor Yellow
        Write-Host 'changed and no longer depend on the Python installed on this computer.' -ForegroundColor Yellow
        Write-Host ''
        # SPARTA (installed with Tools > Options or by the installer) is installed again afterwards
        $sparta = [bool](Get-ChildItem -Path (Join-Path $venvDir 'Lib\site-packages') -Filter 'sparta_solver-*.dist-info' -ErrorAction SilentlyContinue)
        Remove-Item -LiteralPath $venvDir -Recurse -Force
    }
    if ($Offline) {
        Write-Host "Offline package: Python and all packages come from $Offline, nothing is downloaded."
        # SPARTA's wheels stay in the installation: Tools > Options > Install SPARTA uses them (sparta_setup.py)
        $spartaWheels = Join-Path $PSScriptRoot 'sparta-wheels'
        if (Test-Path -LiteralPath $spartaWheels) { Remove-Item -LiteralPath $spartaWheels -Recurse -Force }
        Copy-Item -LiteralPath (Join-Path $Offline 'sparta') -Destination $spartaWheels -Recurse
        # Python 3.13 from offline\python, which has the layout of uv's download mirror
        $env:UV_PYTHON_INSTALL_MIRROR = ([Uri](Join-Path $Offline 'python')).AbsoluteUri
        & $uv python install 3.13
        $code = $LASTEXITCODE
        Remove-Item Env:UV_PYTHON_INSTALL_MIRROR
        if ($code -ne 0) { throw 'Installing Python 3.13 from the offline package failed (uv python install).' }
    }
    if (-not (Test-Path -LiteralPath $venvPy)) {
        Write-Host 'Setting up Python 3.13 ...'
        # --seed: pip in .venv too, for SPARTA (Tools > Options) and packages a user adds by hand
        & $uv venv --clear --seed --python 3.13 @offlineArgs $venvDir
        if ($LASTEXITCODE -ne 0) { throw 'Creating the Python environment failed (uv venv).' }
    }
    Add-VenvVersion
    Write-Host 'Installing Hertzon and its packages (EMerge, Qt, VTK) ...'
    # GitHub sometimes answers a download with a server error (504 Gateway Time-out) for a while; so the
    # installation is tried again a few times with a pause. uv installs exactly the versions of uv.lock and
    # only what differs from .venv; --inexact keeps packages that are not in uv.lock (SPARTA, pip).
    $done = $false
    $waits = @(0, 15, 45, 90)
    for ($i = 0; -not $done -and $i -lt $waits.Count; $i++) {
        if ($i -gt 0) {
            Write-Host "Package installation failed; trying again in $($waits[$i]) s (attempt $($i + 1) of $($waits.Count)) ..." -ForegroundColor Yellow
            Start-Sleep -Seconds $waits[$i]
        }
        if (@(Get-HertzonProcesses)) {
            # an AI app may have started its MCP server again during the installation
            Write-Host 'Hertzon processes were started again during the installation; closing them ...'
            @(Get-HertzonProcesses) | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 2
        }
        if ($Offline) {
            # the same versions from offline\wheels: uv sync only takes the URLs of uv.lock, so uv pip installs
            # the list offline_wheels.py made from uv.lock, then Hertzon itself like uv sync (editable, no deps).
            # Nothing to wait for offline: one attempt.
            & $uv pip install --python $venvPy @offlineArgs -r (Join-Path $Offline 'requirements.txt')
            if ($LASTEXITCODE -eq 0) { & $uv pip install --python $venvPy @offlineArgs --no-deps -e $PSScriptRoot }
            if ($LASTEXITCODE -eq 0) { $done = $true }
            break
        }
        & $uv sync --frozen --inexact --extra test
        if ($LASTEXITCODE -eq 0) { $done = $true }
    }
    if (-not $done) {
        throw ('Package installation failed (see messages above). If a download failed with a server error ' +
               '(5xx), GitHub was not reachable for a while: start the installer again later.')
    }
    # An update that could not remove the old version of a package completely (a file of it was open) leaves an
    # empty <name>-<old version>.dist-info folder next to the new one; Python may then read no version for that
    # package (0.4.21: every solve stopped at the start). Such folders without METADATA are removed.
    Get-ChildItem -Path (Join-Path $venvDir 'Lib\site-packages') -Directory -Filter '*.dist-info' -ErrorAction SilentlyContinue |
        Where-Object { -not (Test-Path -LiteralPath (Join-Path $_.FullName 'METADATA')) } |
        ForEach-Object {
            Write-Host "Removing the leftover package folder $($_.Name)"
            Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
        }
    if ($sparta) {
        Write-Host 'Installing SPARTA again ...'
        '' | & $venvPy -m hertzon.solver.sparta_setup install
        if ($LASTEXITCODE -ne 0) { Write-Host 'SPARTA could not be installed; install it later in Hertzon: Tools > Options > Install SPARTA.' -ForegroundColor Yellow }
    }
    Write-Host 'Preparing the solver (first-time compilation, can take a few minutes) ...'
    # stdin from a pipe: the setup runs unattended (release check) and must never wait for input
    '' | & $venvPy -c "import emerge; print('EMerge', getattr(emerge, '__version__', 'ok'))"
    if ($LASTEXITCODE -ne 0) { throw 'EMerge could not be imported.' }
    # compile all solver kernels now with a small test solve, so the first real solve starts at full speed
    '' | & $venvPy -m hertzon.solver.warmup
    if ($LASTEXITCODE -ne 0) { Write-Host 'Solver kernels could not be prepared now; they are compiled on the first solve.' -ForegroundColor Yellow }
    Set-Content -LiteralPath (Join-Path $PSScriptRoot '.venv\hertzon_installed.txt') -Value (Get-Date)
    Remove-UvCache
    Write-Host ''
    Write-Host 'Hertzon is installed. Start it with Hertzon.exe.' -ForegroundColor Green
    try { Stop-Transcript | Out-Null } catch {}
    Start-Sleep -Seconds 3
    exit 0
} catch {
    Write-Host ''
    Write-Host "ERROR: $_" -ForegroundColor Red
    Remove-UvCache
    Write-Host "Full log: $log"
    try { Stop-Transcript | Out-Null } catch {}
    if (-not $env:CI) { Read-Host 'Press Enter to close' }   # the release check runs it unattended
    exit 1
}
