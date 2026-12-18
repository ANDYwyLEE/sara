@echo off
REM Sara launcher:  sara start | record | run | stop | status | list      (sara -h for help)
REM Cameras and their passwords live in cameras.ini (git-ignored); cameras.example.ini is the template.
REM Uses the project venv when there is one; the package in src\sara does the work (python -m sara).
setlocal
set "PY=python"
if exist "%~dp0venv\Scripts\python.exe" set "PY=%~dp0venv\Scripts\python.exe"
set "PYTHONPATH=%~dp0src;%PYTHONPATH%"
"%PY%" -m sara %*
