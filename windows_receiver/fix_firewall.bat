@echo off
title PhoneMic Windows Firewall Configurator
color 0b

:: Usage: fix_firewall.bat [port] [local|any]   (default: 5001 local; pass 'any' to allow unrestricted Public profile)
set "PM_PORT=%~1"
if "%PM_PORT%"=="" set "PM_PORT=5001"
echo(%PM_PORT%| findstr /r "^[0-9][0-9]*$" >nul
if errorlevel 1 set "PM_PORT=5001"

set "PM_SCOPE=local"
if /i "%~2"=="any" set "PM_SCOPE=any"
set "PM_REMOTEIP=LocalSubnet,192.168.42.0/24,192.168.137.0/24"

echo ===============================================================================
echo        PhoneMic Windows Firewall Fixer  (USB tether + Wi-Fi)     port %PM_PORT% [%PM_SCOPE%]
echo ===============================================================================
echo.

net session >nul 2>&1
if not errorlevel 1 goto :admin
echo [!] Administrator permission is required to change firewall rules.
echo [*] Asking Windows for elevation...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -ArgumentList '%PM_PORT% %PM_SCOPE%' -Verb RunAs"
exit /b

:admin
echo [*] Inbound UDP %PM_PORT% (scope: %PM_SCOPE%)
call :portrule "PhoneMic Receiver (UDP %PM_PORT%)" UDP %PM_PORT%

echo [*] Inbound TCP %PM_PORT% (scope: %PM_SCOPE%)
call :portrule "PhoneMic Receiver (TCP %PM_PORT%)" TCP %PM_PORT%

echo [*] Inbound UDP 5002 (Voice Chat rooms, scope: %PM_SCOPE%)
call :portrule "PhoneMic Voice Chat (UDP 5002)" UDP 5002

if exist "%~dp0PhoneMicReceiver.exe" call :progrule "PhoneMic Receiver App" "%~dp0PhoneMicReceiver.exe"
if exist "%~dp0dist\PhoneMicReceiver.exe" call :progrule "PhoneMic Receiver App Dist" "%~dp0dist\PhoneMicReceiver.exe"

color 0a
echo.
echo ===============================================================================
echo [SUCCESS] Windows Firewall is configured for PhoneMic (port %PM_PORT%)
echo ===============================================================================
if /i "%PM_SCOPE%"=="local" echo Private/Domain allowed; Public profile scoped to LocalSubnet + USB tethering.
if /i "%PM_SCOPE%"=="any" echo Allowed on all profiles (unrestricted Public profile opt-out).
echo.
pause
exit /b 0

:portrule
netsh advfirewall firewall delete rule name="%~1" >nul 2>&1
netsh advfirewall firewall delete rule name="%~1 Public" >nul 2>&1
if /i "%PM_SCOPE%"=="any" goto :portrule_any
netsh advfirewall firewall add rule name="%~1" dir=in action=allow protocol=%2 localport=%3 profile=private,domain enable=yes
netsh advfirewall firewall add rule name="%~1 Public" dir=in action=allow protocol=%2 localport=%3 profile=public remoteip=%PM_REMOTEIP% enable=yes
exit /b 0
:portrule_any
netsh advfirewall firewall add rule name="%~1" dir=in action=allow protocol=%2 localport=%3 profile=any enable=yes
exit /b 0

:progrule
echo [*] Program rule: %~2
netsh advfirewall firewall delete rule name="%~1" >nul 2>&1
netsh advfirewall firewall delete rule name="%~1 Public" >nul 2>&1
if /i "%PM_SCOPE%"=="any" goto :progrule_any
netsh advfirewall firewall add rule name="%~1" dir=in action=allow program="%~2" profile=private,domain enable=yes
netsh advfirewall firewall add rule name="%~1 Public" dir=in action=allow program="%~2" profile=public remoteip=%PM_REMOTEIP% enable=yes
exit /b 0
:progrule_any
netsh advfirewall firewall add rule name="%~1" dir=in action=allow program="%~2" profile=any enable=yes
exit /b 0
