@echo off
rem Builds AOT3 Mod Loader: build\dinput8.dll, copied to ..\dinput8.dll (the shipped copy). Needs Visual Studio 2022 Community.
rem /MT links the C runtime in, so the loader needs nothing but Windows itself.
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
call "%~dp0build_version_res.bat" dinput8.dll "AOT3 Mod Loader" "AOT3 Mod Loader, loads the mods of Attack on Titan 3 (a game mod, not a Microsoft file)"
if errorlevel 1 exit /b 1
cl /nologo /LD /MT /Brepro /guard:cf /EHsc /O2 /W3 /Fobuild\ /Fe:build\dinput8.dll aot3_modloader.cpp build\version.res /link /Brepro /guard:cf /DEF:dinput8.def user32.lib kernel32.lib
if errorlevel 1 exit /b 1
copy /y build\dinput8.dll ..\dinput8.dll >nul
if errorlevel 1 exit /b 1
echo BUILD OK
