<#
.SYNOPSIS
    One-shot build for Windows Desktop Video Frame Player (PyInstaller onedir).

.DESCRIPTION
    Does the same three steps as build_exe.bat, in PowerShell syntax:
      1) backup runtime data (session.json / logs)
      2) build with PyInstaller (onedir + LGPL licenses + slim filters)
      3) restore runtime data

    Python comes from the ACTIVE environment only (conda / uv):
      1) first positional argument (one-off, never persisted)
      2) active conda env (%CONDA_PREFIX%\python.exe)
      3) active venv / uv env (%VIRTUAL_ENV%\Scripts\python.exe)
      4) python on PATH

    No global PYTHON_EXE and no project-local python path file: one source
    of truth keeps other projects untouched and failures easy to diagnose.
    Run from a terminal with the env activated (conda activate / uv).

    libmpv runtime dir: env var VFP_MPV_LIB_DIR wins, else <project>\vendor\mpv.

    NOTE: PYTHONPATH is cleared before the build. In this environment an
    injected PYTHONPATH makes PyInstaller's dist cleanup hit a safety hook.
    This is the PowerShell equivalent of `env -u PYTHONPATH`.

.EXAMPLE
    .\build\build_exe.ps1
    .\build\build_exe.ps1 "D:\software\miniconda3\envs\video-player\python.exe"
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string] $PythonExe
)

$ErrorActionPreference = 'Stop'

$proj = Split-Path -Parent $PSScriptRoot
$backup = Join-Path $PSScriptRoot 'backup_runtime.py'
$spec = Join-Path $PSScriptRoot 'build_exe.spec'
$const = Join-Path $PSScriptRoot 'build_const.py'

function Assert-LastExit([string] $step) {
    if ($LASTEXITCODE -ne 0) {
        throw "$step failed with exit code $LASTEXITCODE"
    }
}

# ---- resolve interpreter -------------------------------------------------
# The active conda / uv environment is the single source of truth.
if (-not $PythonExe -and $env:CONDA_PREFIX) {
    $candidate = Join-Path $env:CONDA_PREFIX 'python.exe'
    if (Test-Path -LiteralPath $candidate) { $PythonExe = $candidate }
}
if (-not $PythonExe -and $env:VIRTUAL_ENV) {
    $candidate = Join-Path $env:VIRTUAL_ENV 'Scripts\python.exe'
    if (Test-Path -LiteralPath $candidate) { $PythonExe = $candidate }
}
if (-not $PythonExe) { $PythonExe = 'python' }

# ---- resolve libmpv ------------------------------------------------------
$mpvDir = Join-Path $proj 'vendor\mpv'
if ($env:VFP_MPV_LIB_DIR) { $mpvDir = $env:VFP_MPV_LIB_DIR }
$mpvDll = Join-Path $mpvDir 'libmpv-2.dll'

Write-Host "Project: $proj"
Write-Host "Python:  $PythonExe"
Write-Host "libmpv:  $mpvDll"

# ---- preflight -----------------------------------------------------------
& $PythonExe -c "import sys, PySide6, PyInstaller; print('  ' + sys.version.split()[0])" 2>$null
if ($LASTEXITCODE -ne 0) {
    throw "Python not usable or missing PySide6 / PyInstaller. Activate the env or pass an interpreter path."
}
if (-not (Test-Path -LiteralPath $mpvDll)) {
    throw "Missing $mpvDll. Put the LGPL libmpv-2.dll there, or set VFP_MPV_LIB_DIR."
}

# ---- clear injected PYTHONPATH ------------------------------------------
$env:PYTHONPATH = $null

# ---- step 1: backup ------------------------------------------------------
Write-Host "Backing up runtime data (session.json / logs) ..."
& $PythonExe $backup backup
Assert-LastExit 'Runtime data backup (aborting before dist is wiped)'

# ---- step 2: build -------------------------------------------------------
Write-Host "Building with PyInstaller (onedir) ..."
& $PythonExe -m PyInstaller --noconfirm --clean `
    --distpath (Join-Path $proj 'dist') `
    --workpath (Join-Path $proj 'output') `
    $spec
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Build failed. Runtime data is kept in .tmp\build-backup; run backup_runtime.py restore later."
    throw "PyInstaller failed with exit code $LASTEXITCODE"
}

# ---- step 3: restore -----------------------------------------------------
Write-Host "Restoring runtime data ..."
& $PythonExe $backup restore
if ($LASTEXITCODE -ne 0) {
    Write-Warning "Restore failed. Check .tmp\build-backup manually."
}

# ---- report --------------------------------------------------------------
$distDir = (& $PythonExe $const 2>$null)
Assert-LastExit 'Resolve dist directory (build_const.py)'
$exeName = (& $PythonExe $const --name 2>$null)
Assert-LastExit 'Resolve output name (build_const.py --name)'

Write-Host ""
Write-Host "Done: $(Join-Path $distDir "$exeName.exe")"
Write-Host "NOTE: distribute the WHOLE folder, including _internal and vendor\mpv."
Write-Host "      A single-file exe will break libmpv DLL discovery."
