@echo off
REM ============================================================
REM  Build script: Windows Desktop Video Frame Player (libmpv backend)
REM  Requires: conda env (PySide6 + PyInstaller) + libmpv DLL
REM  Output:   dist\VideoFramePlayer\VideoFramePlayer.exe  (onedir)
REM            The folder name lives in build\build_const.py (OUTPUT_NAME,
REM            fixed, no version suffix); this script asks it instead of
REM            hard-coding a path.
REM
REM  Python comes from the ACTIVE environment only (conda / uv):
REM    1) first argument:      build_exe.bat "D:\your\env\python.exe"  (one-off)
REM    2) active conda env:    %CONDA_PREFIX%\python.exe
REM    3) active venv / uv:    %VIRTUAL_ENV%\Scripts\python.exe
REM    4) python on PATH
REM  No global PYTHON_EXE and no project-local python path file: one source
REM  of truth keeps other projects untouched and failures easy to diagnose.
REM  Run from a terminal with the env activated (conda activate / uv).
REM
REM  libmpv runtime dir: env var VFP_MPV_LIB_DIR wins, else project vendor\mpv
REM  (same lookup order as player\mpv_runtime.py)
REM
REM  Runtime data (session.json / logs) lives in the output folder, which
REM  PyInstaller empties on rebuild. backup_runtime.py saves it before the
REM  build and puts it back afterwards, so viewing history is never lost.
REM
REM  All messages are ASCII on purpose: cmd uses the OEM code page by
REM  default, non-ASCII text in a UTF-8 .bat would render as garbage.
REM ============================================================
setlocal
set "PROJ=%~dp0.."

set "PY=%~1"
if not defined PY if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\python.exe" set "PY=%CONDA_PREFIX%\python.exe"
if not defined PY if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "PY=%VIRTUAL_ENV%\Scripts\python.exe"
if not defined PY set "PY=python"

set "MPVDIR=%PROJ%\vendor\mpv"
if defined VFP_MPV_LIB_DIR set "MPVDIR=%VFP_MPV_LIB_DIR%"

echo Python: %PY%
echo libmpv: %MPVDIR%

"%PY%" -c "import sys, PySide6, PyInstaller; print('  ' + sys.version.split()[0])" 2>nul
if errorlevel 1 (
  echo [ERROR] Python not usable or missing PySide6 / PyInstaller: %PY%
  echo Activate your conda / uv env first, or pass it as an argument.
  pause
  exit /b 1
)
if not exist "%MPVDIR%\libmpv-2.dll" (
  echo [ERROR] Missing %MPVDIR%\libmpv-2.dll
  echo Put the LGPL libmpv-2.dll there ^(zhongfly/mpv-winbuild^),
  echo or set VFP_MPV_LIB_DIR to a directory that contains it.
  pause
  exit /b 1
)

REM PyInstaller empties the dist output folder, which is also the frozen data
REM root (session.json + logs). Save them first, put them back afterwards.
REM Both helper scripts resolve the real output folder themselves through
REM build\build_const.py, so renaming the artifact never leaves a stale or
REM silently-no-op hard-coded path in this file.
echo Backing up runtime data (session.json / logs) ...
"%PY%" "%~dp0backup_runtime.py" backup
if errorlevel 1 (
  echo [ERROR] Runtime data backup failed; aborting before PyInstaller wipes the dist folder.
  echo         Your viewing data in the existing build is still intact.
  pause
  exit /b 1
)

echo Building with PyInstaller (onedir) ...
"%PY%" -m PyInstaller --noconfirm --clean --distpath "%PROJ%\dist" --workpath "%PROJ%\output" "%~dp0build_exe.spec"
if errorlevel 1 (
  echo [ERROR] Build failed. See the log above.
  echo Runtime data is kept in .tmp\build-backup; run backup_runtime.py restore later.
  pause
  exit /b 1
)

REM Ask build_const.py where the artifact actually landed (name is defined there).
REM NOTE: do NOT use `for /f ... in ('"%PY%" ...')` here: cmd strips the outer
REM quotes around a quoted executable path inside FOR. Writing the answer to a
REM temp file and reading it with set /p is immune to that quoting trap.
REM The probe file lives in the project's own .tmp\ (gitignored), never %TEMP%.
set "PROBE_DIR=%PROJ%\.tmp"
if not exist "%PROBE_DIR%" mkdir "%PROBE_DIR%"
set "CONST_OUT=%PROBE_DIR%\vfp_build_const.txt"
set "CONST_NAME=%PROBE_DIR%\vfp_build_name.txt"
set "DISTDIR="
"%PY%" "%~dp0build_const.py" > "%CONST_OUT%" 2>nul
if errorlevel 1 (
  echo [ERROR] Could not resolve the dist folder: build\build_const.py failed.
  echo         Run: "%PY%" "%~dp0build_const.py"  to see the reason.
  del "%CONST_OUT%" 2>nul
  pause
  exit /b 1
)
set /p DISTDIR=<"%CONST_OUT%"
del "%CONST_OUT%" 2>nul
if not defined DISTDIR (
  echo [ERROR] Could not resolve the dist folder; see build\build_const.py
  pause
  exit /b 1
)
if not exist "%DISTDIR%" (
  echo [ERROR] build_const.py returned a path that does not exist: %DISTDIR%
  pause
  exit /b 1
)
REM Output base name has exactly one source: build_const.OUTPUT_NAME.
"%PY%" "%~dp0build_const.py" --name > "%CONST_NAME%" 2>nul
if errorlevel 1 (
  echo [ERROR] Could not read output name: build\build_const.py --name failed.
  del "%CONST_OUT%" 2>nul
  del "%CONST_NAME%" 2>nul
  pause
  exit /b 1
)
set "EXENAME="
set /p EXENAME=<"%CONST_NAME%"
del "%CONST_NAME%" 2>nul
if not defined EXENAME (
  echo [ERROR] build_const.py --name returned an empty output name.
  pause
  exit /b 1
)
echo Output dir: %DISTDIR%

echo Restoring runtime data ...
"%PY%" "%~dp0backup_runtime.py" restore
if errorlevel 1 (
  echo [ERROR] Runtime data restore failed; check .tmp\build-backup manually.
)
echo.
if defined DISTDIR (
  echo Done: %DISTDIR%\%EXENAME%.exe
) else (
  echo Done: see %PROJ%\dist
)
echo NOTE: distribute the WHOLE folder, including _internal and vendor\mpv.
echo       A single-file exe will break libmpv DLL discovery.
pause
endlocal
