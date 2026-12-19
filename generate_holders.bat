@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo Virtual environment .venv was not found.
  exit /b 1
)

if "%~1"=="" (
  echo Drop a STEP folder onto this batch, or pass the folder as an argument.
  echo Example: generate_holders.bat "C:\path\to\holders\NIKKEN"
  exit /b 1
)

if /I "%~1"=="--help" (
  ".venv\Scripts\python.exe" generate_holders.py --help
  exit /b %ERRORLEVEL%
)

set "INPUT=%~1"
set "OUTPUT=%~2"
if "%OUTPUT%"=="" set "OUTPUT=%~dp0output\%~n1"

".venv\Scripts\python.exe" generate_holders.py --input "%INPUT%" --output "%OUTPUT%"
set "CODE=%ERRORLEVEL%"
echo.
echo Output: %OUTPUT%
exit /b %CODE%
