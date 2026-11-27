@echo off
REM Lance Compta sur http://localhost:8000 (Windows)
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv
  .venv\Scripts\pip install -q -r requirements.txt
)
if not exist .env copy .env.example .env
echo Compta demarre sur http://localhost:8000  (Ctrl+C pour arreter)
start "" http://localhost:8000
.venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
