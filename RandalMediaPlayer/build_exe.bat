@echo off
rem Builds dist\RandalMediaPlayer.exe (needs 64-bit Python 3.10+ on PATH).
rem Install 64-bit VLC first to have its engine packed inside the EXE.
cd /d "%~dp0"
python -m pip install -r requirements.txt || goto :fail
python -m PyInstaller --noconfirm RandalMediaPlayer.spec || goto :fail
echo Done: dist\RandalMediaPlayer.exe
pause
exit /b 0
:fail
echo Build failed.
pause
exit /b 1
