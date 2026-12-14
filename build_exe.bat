@echo off
REM WeatherToolkit pack: dist\fy_app\ (pywebview GUI, onedir mode - for installer / portable zip)
REM Requires: pip install -r requirements.txt pyinstaller
setlocal
cd /d "%~dp0"

set DATA=--add-data "%~dp0data\ne_10m_coastline.shp;." --add-data "%~dp0data\ne_10m_admin_0_countries.shp;." --add-data "%~dp0data\ne_110m_coastline.geojson;." --add-data "%~dp0data\tle_fy3_fallback.txt;."
set UI=--add-data "%~dp0src\ui\index.html;ui" --add-data "%~dp0src\ui\app.css;ui" --add-data "%~dp0src\ui\app.js;ui" --add-data "%~dp0src\ui\lib;ui\lib"

echo === [1/2] fy_app (onedir) ===
pyinstaller --clean -y -D -w %DATA% %UI% --distpath dist --workpath build\work --specpath build --hidden-import webview.platforms.edgechromium --hidden-import webview.platforms.winforms src\fy_app.py || goto :err

echo.
echo [2/2] cleanup workpath
if exist build\work rmdir /s /q build\work

echo.
echo Done! Output: dist\fy_app\fy_app.exe
goto :eof

:err
echo Build failed. Install pyinstaller first: pip install pyinstaller
exit /b 1
