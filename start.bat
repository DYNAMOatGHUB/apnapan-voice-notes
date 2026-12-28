@echo off
cd /d "%~dp0"
where py >nul 2>nul && (py app.py --open) || (python app.py --open)
pause
