@echo off
rem Author: Ralph Danquah-Acquah, danquahr@iastate.edu
rem Date: 3 December 2026
rem Activate the configured licensed Pro environment and run the daily updater.
rem Forward command-line arguments and return the Python process exit code.
setlocal
set "RACCOON_PRO_INSTALL="
set "RACCOON_PRO_PYTHON="
set "RACCOON_PRO_ENV="
set "RACCOON_BOOT_ID="
set "RACCOON_SCRIPT_DIR=%~dp0"
set "RACCOON_PROJECT_ROOT=%~dp0.."
cd /d "%RACCOON_PROJECT_ROOT%" || exit /b 10
if not exist "output\daily_logs" mkdir "output\daily_logs"
if not exist "output\daily_logs" exit /b 10
for /f %%I in ('powershell.exe -NoLogo -NoProfile -NonInteractive -Command "[DateTime]::UtcNow.ToString('yyyyMMddTHHmmssfffZ')"') do set "RACCOON_BOOT_ID=%%I"
if not defined RACCOON_BOOT_ID set "RACCOON_BOOT_ID=unknown_%RANDOM%"
set "RACCOON_BOOT_LOG=output\daily_logs\bootstrap_%RACCOON_BOOT_ID%.log"
echo Bootstrap started %date% %time% > "%RACCOON_BOOT_LOG%"
if not exist "output\daily_update_config.json" goto config_failed

rem Read only the non-secret runtime paths written by the setup script.
for /f "delims=" %%I in ('powershell.exe -NoLogo -NoProfile -NonInteractive -Command "$c=ConvertFrom-Json -InputObject (Get-Content -LiteralPath (Join-Path $env:RACCOON_PROJECT_ROOT 'output\daily_update_config.json') -Raw); $c.pro_install" 2^>nul') do set "RACCOON_PRO_INSTALL=%%I"
for /f "delims=" %%I in ('powershell.exe -NoLogo -NoProfile -NonInteractive -Command "$c=ConvertFrom-Json -InputObject (Get-Content -LiteralPath (Join-Path $env:RACCOON_PROJECT_ROOT 'output\daily_update_config.json') -Raw); $c.pro_python" 2^>nul') do set "RACCOON_PRO_PYTHON=%%I"
if not defined RACCOON_PRO_INSTALL goto config_failed
if not defined RACCOON_PRO_PYTHON goto config_failed
if not exist "%RACCOON_PRO_INSTALL%\bin\Python\Scripts\activate.bat" goto activation_failed
if not exist "%RACCOON_PRO_PYTHON%" goto activation_failed
for %%A in ("%RACCOON_PRO_PYTHON%") do set "RACCOON_PRO_ENV=%%~dpA"

rem Activation output is suppressed. The Python runner redacts its own library log.
set "CONDA_SKIPCHECK=1"
call "%RACCOON_PRO_INSTALL%\bin\Python\Scripts\activate.bat" "%RACCOON_PRO_ENV%." >nul 2>&1
if errorlevel 1 goto activation_failed
"%RACCOON_PRO_PYTHON%" -B "%RACCOON_SCRIPT_DIR%daily_update.py" %* >> "%RACCOON_BOOT_LOG%" 2>&1
set "RACCOON_EXIT=%ERRORLEVEL%"
echo Exit %RACCOON_EXIT% at %date% %time% >> "%RACCOON_BOOT_LOG%"
exit /b %RACCOON_EXIT%

:config_failed
echo FAILED: Run register_daily_task.ps1 to configure local interpreter paths. >> "%RACCOON_BOOT_LOG%"
exit /b 10
:activation_failed
echo FAILED: Configured ArcGIS environment activation. Check the local paths. >> "%RACCOON_BOOT_LOG%"
exit /b 10
