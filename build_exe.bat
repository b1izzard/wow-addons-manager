@echo off
rem Builds a standalone dist\wam.exe that runs without Python installed.
rem Requires Python 3.9+ on the build machine.
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller || exit /b 1
python -m PyInstaller --noconfirm --onefile --console --name wam wam_launcher.py || exit /b 1
echo.
echo Built %~dp0dist\wam.exe
