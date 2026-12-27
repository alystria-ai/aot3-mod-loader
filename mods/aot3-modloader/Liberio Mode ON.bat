@echo off
rem Project Liberio starts the game without Mod Loader when the game folder has a dinput8.dll (older versions refuse to start).
rem This makes AOT3 Mod Loader the game's XAudio2_9.dll instead, which Liberio does not look at, and moves the .asi files of
rem scripts and plugins into plugins\asi. Nothing is deleted. Close the game first. Add the word check to only see what would happen.
setlocal
set "HERE=%~dp0"
set "PY=%HERE%..\..\runtime\python\python.exe"
if not exist "%PY%" set "PY=python"
set "MODE=on"
if /i "%~1"=="check" set "MODE=check"
"%PY%" -I "%HERE%liberio_mode.py" %MODE%
set "RC=%ERRORLEVEL%"
if "%RC%"=="9009" echo Python was not found. Extract the Mod Loader download into the game folder again, then run this file again.
echo.
echo Run this file again after you update the Mod Loader or another mod, if Liberio says it found another mod.
pause
exit /b %RC%
