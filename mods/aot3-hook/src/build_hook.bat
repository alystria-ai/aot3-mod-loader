@echo off
rem Builds AOT3 Hook v29, the aot3_hook.dll plugin of AOT3 Mod Loader: build\aot3_hook.dll, copied to ..\aot3_hook.dll (the shipped
rem copy). Needs Visual Studio 2022 Community. /MT links the C runtime in, so the plugin needs nothing but Windows.
if not defined VCVARS64 set "VCVARS64=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
call "%VCVARS64%" >nul
if errorlevel 1 exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
cl /nologo /LD /MT /EHsc /O2 /W3 /Fobuild\ /Fe:build\aot3_hook.dll aot_bg_mod.cpp user32.lib kernel32.lib
if errorlevel 1 exit /b 1
copy /y build\aot3_hook.dll ..\aot3_hook.dll >nul
if errorlevel 1 exit /b 1
echo BUILD OK