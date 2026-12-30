@echo off
rem Builds AOT3 Launcher: build\aot3_launcher.dll, copied to ..\aot3_launcher.dll (the shipped copy). Needs Visual Studio 2022 Community.
if not defined VCVARS64 set "VCVARS64=C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat"
call "%VCVARS64%" >nul
if errorlevel 1 exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
cl /nologo /LD /MT /O2 /W3 /GS /Fobuild\ /Fe:build\aot3_launcher.dll aot_launcher.c kernel32.lib /link /DYNAMICBASE /NXCOMPAT
if errorlevel 1 exit /b 1
copy /y build\aot3_launcher.dll ..\aot3_launcher.dll >nul
if errorlevel 1 exit /b 1
echo BUILD OK
