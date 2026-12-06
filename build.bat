@echo off
setlocal
cd /d "%~dp0"

echo Installing dependencies...
pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :error

echo.
echo Building EyeCare.exe ...
pyinstaller --noconsole --onefile --name EyeCare --icon eyecare.ico --add-data "eyecare.ico;." eyecare.py
if errorlevel 1 goto :error

powershell -NoProfile -Command "Compress-Archive -Force -Path dist\EyeCare.exe -DestinationPath dist\EyeCare.zip"

for /f %%v in ('python eyecare.py --version') do set VERSION=%%v

set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC goto :noinstaller

echo.
echo Building the installer ...
"%ISCC%" /DMyAppVersion=%VERSION% installer.iss
if errorlevel 1 goto :error

echo.
echo Done. Files created:
echo   dist\EyeCare.exe              the app on its own
echo   dist\EyeCare.zip              the app zipped for sharing
echo   installer\EyeCare-Setup.exe   the installer
goto :end

:noinstaller
echo.
echo Done. Files created:
echo   dist\EyeCare.exe
echo   dist\EyeCare.zip
echo.
echo To also build the installer, install Inno Setup 6 from https://jrsoftware.org/isdl.php
echo and then run this file again.
goto :end

:error
echo.
echo Something went wrong. Scroll up to see the error message.

:end
echo.
pause
