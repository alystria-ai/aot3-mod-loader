@echo off
rem Builds the key block test: build\test_keyblock.exe (run it with no arguments, exit code 0 means all checks passed).
call "C:\Program Files\Microsoft Visual Studio\2022\Community\VC\Auxiliary\Build\vcvars64.bat" >nul
if errorlevel 1 exit /b 1
cd /d "%~dp0"
if not exist build mkdir build
cl /nologo /EHsc /O2 /W3 /Fobuild\ /Fe:build\test_keyblock.exe test_keyblock.cpp kernel32.lib
if errorlevel 1 exit /b 1
echo BUILD OK
