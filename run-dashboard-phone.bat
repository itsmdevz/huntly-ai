@echo off
rem Phone access on the same WiFi. Set the password ONCE in your .env file:
rem   HUNTLY_DASHBOARD_PASSWORD=your-long-password
rem (never type it into this file; this file may be shared or committed)
cd /d "%~dp0"
call .venv\Scripts\activate
python -m huntly.dashboard --lan
pause
