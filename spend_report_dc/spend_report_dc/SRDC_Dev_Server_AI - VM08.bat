@echo off
:: Set the title of the Command Prompt window to the batch file name
title SRDC Dev SERVER - Dev repo


@echo off
:: Set the base path
set "BasePath=C:\Users\SVC_PowerAutomate2\RPA_PROJECTS\Development\SpendReportDataCleaning-DevRepo\Spend Report Data Cleaning"

:: Check if the base path exists
if not exist "%BasePath%" (
    echo Error: BasePath does not exist: %BasePath%
    pause
    exit /b 1
)

:: Activate the virtual environment
call "%BasePath%\venv\Scripts\activate.bat"
if errorlevel 1 (
    echo Error: Failed to activate the virtual environment.
    pause
    exit /b 1
)

:: Change directory to the project folder
cd "%BasePath%\spend_report_dc"
if errorlevel 1 (
    echo Error: Failed to change directory to %BasePath%\spend_report_dc.
    pause
    exit /b 1
)

:: Run the server and capture errors
python manage.py runserver 172.16.87.119:8001
if errorlevel 1 (
    echo Error: Failed to start the server.
    pause
    exit /b 1
)

:: Keep the window open
echo Server started successfully. Press any key to exit.
pause
