@echo off
rem Undoes Liberio Mode ON.bat: AOT3 Mod Loader is the game's dinput8.dll again and the .asi files go back where they were.
rem Nothing is deleted. Close the game first.
setlocal
set "HERE=%~dp0"
set "PY=%HERE%..\..\runtime\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -I "%HERE%liberio_mode.py" off
set "RC=%ERRORLEVEL%"
if "%RC%"=="9009" echo Python was not found. Extract the Mod Loader download into the game folder again, then run this file again.
echo.
pause
exit /b %RC%
