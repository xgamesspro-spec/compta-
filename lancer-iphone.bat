@echo off
REM Rend Compta accessible depuis votre iPhone (meme Wi-Fi). Mot de passe obligatoire.
cd /d "%~dp0"
if not exist .venv (
  py -3 -m venv .venv
  .venv\Scripts\pip install -q -r requirements.txt
)
if not exist .env copy .env.example .env
findstr /R /C:"^COMPTA_MOT_DE_PASSE=." .env >nul || (
  echo Definissez d abord COMPTA_MOT_DE_PASSE dans le fichier .env puis relancez.
  notepad .env
  pause
  exit /b 1
)
echo Sur votre iPhone, ouvrez Safari a l adresse http://ADRESSE-IP-DU-PC:8000
echo (adresse IPv4 ci-dessous) puis Partager - Sur l ecran d accueil.
ipconfig | findstr /C:"IPv4"
.venv\Scripts\python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
