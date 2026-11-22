@echo off
echo Installing dependencies...
pip install -r requirements.txt pyinstaller
echo Building EyeCare.exe...
pyinstaller --noconsole --onefile --name EyeCare eyecare.py
echo.
echo Done. Your app is at dist\EyeCare.exe
pause
