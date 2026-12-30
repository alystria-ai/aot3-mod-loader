@echo off
rem Builds AOT3 Mod Loader: build\dinput8.dll, copied to ..\dinput8.dll (the shipped copy). Needs Visual Studio 2022 Community.
rem /MT links the C runtime in, so the loader needs nothing but Windows itself.
if not defined VCVARS64 set "VCVARS64=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
call "%VCVARS64%" >nul
if errorlevel 1 exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
cl /nologo /LD /MT /EHsc /O2 /W3 /Fobuild\ /Fe:build\dinput8.dll aot3_modloader.cpp /link /DEF:dinput8.def user32.lib kernel32.lib
if errorlevel 1 exit /b 1
copy /y build\dinput8.dll ..\dinput8.dll >nul
if errorlevel 1 exit /b 1
echo BUILD OK
