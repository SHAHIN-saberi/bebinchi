@echo off
REM ---------------------------------------------------------------------------
REM  Launcher for the Windows wizard.
REM
REM  This file is deliberately tiny and contains no logic. It exists for two
REM  reasons, and both are about a window that closes before anything can be
REM  read:
REM
REM    1. A .bat started by double-click runs in a console that closes the
REM       moment the script ends, so a failure message is gone instantly. The
REM       `pause` at the bottom covers that.
REM    2. If the PowerShell file has a syntax error, nothing inside it runs --
REM       including any `pause` it might contain. Only this file can catch
REM       that, so it checks the exit code and pauses on failure.
REM
REM  The real work is in docker-wizard.ps1. Every previous version of this
REM  wizard put the logic in batch and paid for it on every feature; see the
REM  comment block at the top of the .ps1.
REM ---------------------------------------------------------------------------
setlocal
title BebinChi - Windows setup
cd /d "%~dp0"

REM `cd /d "%~dp0"` is quoted because the checkout can live under a path with
REM spaces in it, which is normal on a Windows desktop. The codepage is
REM deliberately left alone: `chcp 65001` makes `goto`/`call` behave oddly in
REM some console hosts, and this file's job is to stay boring and reliable.
REM PowerShell writes its own output, so it does not depend on this setting.

where powershell >nul 2>&1
if errorlevel 1 goto no_powershell

REM A downloaded checkout carries the mark-of-the-web, and an unsigned script
REM blocked by ExecutionPolicy is the usual first failure on a fresh machine.
powershell -NoProfile -ExecutionPolicy Bypass ^
  -Command "Unblock-File -LiteralPath '%~dp0docker-wizard.ps1' -ErrorAction SilentlyContinue" >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0docker-wizard.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"

if not "%EXIT_CODE%"=="0" goto failed
exit /b 0

:failed
echo.
echo [!] Setup did not finish. Exit code %EXIT_CODE%.
echo     The transcript is in setup-log.txt, next to the repository.
echo.
pause
exit /b %EXIT_CODE%

:no_powershell
echo.
echo [!] Windows PowerShell was not found on this PC.
echo     It ships with every supported Windows version; if it is missing,
echo     check that this is not a stripped-down or Server Core install.
echo.
pause
exit /b 1
