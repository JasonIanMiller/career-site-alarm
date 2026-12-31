@echo off
rem Career Site Alarm commands by hand. Examples:
rem   alarm.cmd status
rem   alarm.cmd clear "Example Gardens"
rem   alarm.cmd run --dry
setlocal
cd /d "%~dp0"
"%LOCALAPPDATA%\career-site-alarm\venv\Scripts\python.exe" -B -m sitealarm %*
exit /b %ERRORLEVEL%
