@echo off
setlocal

call python -m pip install -r requirements.txt
call python -m pip install pyinstaller
call python -m PyInstaller --onefile --collect-all PIL --add-data "agent\templates;agent\templates" --add-data "agent\static;agent\static" --name print-agent print_agent.py

echo.
echo Build finished. EXE path: dist\print-agent.exe
echo Put .env in the same folder where you run the EXE.

endlocal
