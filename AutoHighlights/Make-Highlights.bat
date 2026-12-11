@echo off
setlocal
if "%~1"=="" (
    echo Drag a Delta Force MP4 onto this file.
    pause
    exit /b 2
)
"%~dp0..\.venv\Scripts\python.exe" "%~dp0auto_highlights.py" "%~1"
if errorlevel 1 echo Processing failed. See the error above.
pause
