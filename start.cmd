@echo off
setlocal
cd /d "%~dp0"
for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)"') do set "IV2_PYTHON=%%P"
if not defined IV2_PYTHON (
  echo Python 3 is required.
  pause
  exit /b 1
)
"%IV2_PYTHON%" -c "import tkinter; from PIL import Image" >nul 2>nul
if errorlevel 1 (
  echo Tkinter and Pillow are required. Use: python -m pip install Pillow
  pause
  exit /b 1
)
set "IV2_PYTHONW=%IV2_PYTHON:python.exe=pythonw.exe%"
if /I "%~1"=="--check" exit /b 0
start "" "%IV2_PYTHONW%" "%~dp0viewer.py"
