@echo off
REM WeatherToolkit 一键打包: 生成 dist\fy4_gui.exe 与 dist\fy4_gui_dl.exe
REM 前置: pip install -r requirements.txt pyinstaller
setlocal
cd /d "%~dp0"

set DATA=--add-data "data\ne_10m_coastline.shp;." --add-data "data\ne_10m_admin_0_countries.shp;." --add-data "data\ne_110m_coastline.geojson;."

echo === [1/2] fy4_gui.exe ===
pyinstaller --clean -F -w %DATA% --distpath dist --workpath build\work --specpath build src\fy4_gui.py || goto :err

echo === [2/2] fy4_gui_dl.exe ===
pyinstaller -F -w %DATA% --distpath dist --workpath build\work --specpath build src\fy4_gui_dl.py || goto :err

echo.
echo 完成! 产物: dist\fy4_gui.exe  dist\fy4_gui_dl.exe
goto :eof

:err
echo 打包失败, 请检查 pyinstaller 是否安装: pip install pyinstaller
exit /b 1
