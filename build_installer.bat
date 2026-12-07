@echo off
REM WeatherToolkit installer build: onedir pack -> Inno Setup -> portable zip
REM Version auto-taken from latest git tag (v-prefix stripped). Override: build_installer.bat 4.0.0
setlocal
cd /d "%~dp0"

set VER=%~1
if not "%VER%"=="" goto :ver_ok
for /f "delims=" %%v in ('git describe --tags --abbrev^=0') do set TAGV=%%v
if "%TAGV%"=="" set TAGV=v4.0.0
set VER=%TAGV:~1%
:ver_ok
if "%VER%"=="" set VER=4.0.0

echo === [1/3] PyInstaller onedir ===
call build_exe.bat || goto :err

echo === [2/3] Inno Setup installer ===
set ISCC="C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="C:\Program Files\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist %ISCC% (
  echo Inno Setup 6 not found: winget install JRSoftware.InnoSetup
  goto :err
)
%ISCC% /DAPPVER=%VER% installer.iss || goto :err

echo === [3/3] portable zip ===
if exist dist\portable rmdir /s /q dist\portable
mkdir dist\portable
xcopy /e /i /q "dist\fy_app" "dist\portable\WeatherToolkit\" >nul || goto :err
powershell -NoProfile -Command "Compress-Archive -Path 'dist\portable\WeatherToolkit' -DestinationPath 'dist\WeatherToolkit-%VER%-win64-portable.zip' -Force" || goto :err
rmdir /s /q dist\portable

echo === [4/3] copy releases to software dir ===
REM Separate software from project: sync latest Setup+zip to software dir.
REM Override location with env var SOFTDIR if needed.
if "%SOFTDIR%"=="" set SOFTDIR=D:\HAM\Weather Demode\WeatherToolkit
if exist "%SOFTDIR%" (
  copy /y "installer\WeatherToolkit-Setup-%VER%-x64.exe" "%SOFTDIR%" >nul || goto :err
  copy /y "dist\WeatherToolkit-%VER%-win64-portable.zip" "%SOFTDIR%" >nul || goto :err
  echo Copied to %SOFTDIR%
)

echo.
echo Done! Version %VER%
echo   installer\WeatherToolkit-Setup-%VER%-x64.exe
echo   dist\WeatherToolkit-%VER%-win64-portable.zip
goto :eof

:err
echo Build failed.
exit /b 1
