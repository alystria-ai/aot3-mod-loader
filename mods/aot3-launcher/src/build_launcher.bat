@echo off
rem Builds AOT3 Launcher: build\aot3_launcher.dll, copied to ..\aot3_launcher.dll (the shipped copy). Needs Visual Studio 2022 Community.
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
call "%~dp0..\..\aot3-modloader\src\build_version_res.bat" aot3_launcher.dll "AOT3 Mod Loader" "AOT3 Launcher, starts the AOT3 mods together with the game"
if errorlevel 1 exit /b 1
cl /nologo /LD /MT /Brepro /guard:cf /O2 /W3 /GS /Fobuild\ /Fe:build\aot3_launcher.dll aot_launcher.c kernel32.lib build\version.res /link /Brepro /guard:cf /DYNAMICBASE /NXCOMPAT
if errorlevel 1 exit /b 1
copy /y build\aot3_launcher.dll ..\aot3_launcher.dll >nul
if errorlevel 1 exit /b 1
echo BUILD OK
