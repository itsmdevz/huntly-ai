@echo off
cd /d "%~dp0"
call .venv\Scripts\activate
huntly auto all
pause
