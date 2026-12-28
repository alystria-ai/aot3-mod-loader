@echo off
rem Makes build\version.res of the DLL built in the current src folder, after vcvars64.bat: build_version_res.bat FILE "Product" "Description"
rem The version is the one in ..\release.json of that mod, so it changes only when the mod's own version does.
set "VER_FILE=%~1"
set "VER_PRODUCT=%~2"
set "VER_DESCRIPTION=%~3"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; $v=(Get-Content -Raw ..\release.json | ConvertFrom-Json).version; $n=(@($v.Split('.'))+@('0','0','0'))[0..3] -join ','; $q=[string][char]34; $out=@(('#define VER_NUMBER '+$n), ('#define VER_TEXT '+$q+$v+$q)); foreach($k in 'VER_FILE','VER_PRODUCT','VER_DESCRIPTION'){ $out+='#define '+$k+' '+$q+[Environment]::GetEnvironmentVariable($k)+$q }; Set-Content -Encoding ascii build\version_values.h $out"
if errorlevel 1 exit /b 1
rc /nologo /i build /fo build\version.res "%~dp0version.rc"
