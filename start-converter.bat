@echo off
rem Starts the HDR Pano Converter from the Python sources (Windows). Creates .venv and installs the requirements on the first run.
rem (The ready-made HDRPano-Converter.exe from the Releases page needs no Python at all.)
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3 -m venv .venv 2>nul || python -m venv .venv
  if errorlevel 1 ( echo Python 3.10 or newer is needed: https://www.python.org/downloads/ & pause & exit /b 1 )
)
fc /b requirements.txt .venv\requirements.installed >nul 2>nul
if errorlevel 1 (
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
  if errorlevel 1 ( echo Installing the requirements failed. & pause & exit /b 1 )
  copy /y requirements.txt .venv\requirements.installed >nul
)
.venv\Scripts\python portable\converter_gui.py %*
