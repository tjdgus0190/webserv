@echo off
cd /d %~dp0
if not exist .venv (
  echo First run: creating venv and installing packages...
  python -m venv .venv
)
call .venv\Scripts\activate
pip install -q -r requirements.txt
python server.py
pause
