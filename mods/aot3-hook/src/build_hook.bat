@echo off
rem Builds AOT3 Hook v29, the aot3_hook.dll plugin of AOT3 Mod Loader: build\aot3_hook.dll, copied to ..\aot3_hook.dll (the shipped
rem copy). Needs Visual Studio 2022 Community. /MT links the C runtime in, so the plugin needs nothing but Windows.
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
call "%~dp0..\..\aot3-modloader\src\build_version_res.bat" aot3_hook.dll "AOT3 Mod Loader" "AOT3 Hook, keeps Attack on Titan 3 running in the background and gives the mods their keys"
if errorlevel 1 exit /b 1
cl /nologo /LD /MT /Brepro /guard:cf /EHsc /O2 /W3 /Fobuild\ /Fe:build\aot3_hook.dll aot_bg_mod.cpp user32.lib kernel32.lib build\version.res /link /Brepro /guard:cf
if errorlevel 1 exit /b 1
copy /y build\aot3_hook.dll ..\aot3_hook.dll >nul
if errorlevel 1 exit /b 1
echo BUILD OK