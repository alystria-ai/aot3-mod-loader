@echo off
rem Puts AOT3 Mod Loader back when another mod's dinput8.dll replaced it.
rem Moves that mod's dinput8.dll to where Mod Loader can run it. Nothing is deleted.
rem It also moves a mod that was copied into the game folder with its zip's own folder into place.
rem Close the game first. Add the word --check to only see what would happen, or --undo to put the moved files back.
setlocal
set "HERE=%~dp0"
set "PY=%HERE%..\..\runtime\python\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -I "%HERE%othermods.py" %*
set "RC=%ERRORLEVEL%"
if "%RC%"=="9009" echo Python was not found. Extract the Mod Loader download into the game folder again, then run this file again.
echo.
pause
exit /b %RC%
