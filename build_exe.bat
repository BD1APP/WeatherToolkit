@echo off
REM WeatherToolkit one-click packaging: dist\fy_app.exe (pywebview GUI, single file)
REM Requires: pip install -r requirements.txt pyinstaller
setlocal
cd /d "%~dp0"

set DATA=--add-data "%~dp0data\ne_10m_coastline.shp;." --add-data "%~dp0data\ne_10m_admin_0_countries.shp;." --add-data "%~dp0data\ne_110m_coastline.geojson;."
set UI=--add-data "%~dp0src\ui\index.html;ui" --add-data "%~dp0src\ui\app.css;ui" --add-data "%~dp0src\ui\app.js;ui"

echo === [1/2] fy_app.exe ===
pyinstaller --clean -F -w %DATA% %UI% --distpath dist --workpath build\work --specpath build --hidden-import webview.platforms.edgechromium --hidden-import webview.platforms.winforms src\fy_app.py || goto :err

echo.
echo [2/2] cleanup workpath
if exist build\work rmdir /s /q build\work

echo.
echo Done! Output: dist\fy_app.exe
goto :eof

:err
echo Build failed. Install pyinstaller first: pip install pyinstaller
exit /b 1
