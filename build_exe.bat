@echo off
rem Builds a standalone dist\wam.exe that runs without Python installed, then
rem adds the dist folder to your user PATH so "wam" works in new terminals.
rem Requires Python 3.9+ on the build machine. Uses the py launcher, or
rem python if py is not installed.
setlocal
cd /d "%~dp0"
set "PY=python"
where py >nul 2>nul && set "PY=py"
%PY% -m pip install --upgrade pyinstaller || exit /b 1
%PY% -m PyInstaller --noconfirm --onefile --console --name wam wam_launcher.py || exit /b 1
echo.
echo Built %~dp0dist\wam.exe
echo.

rem Add dist to the user PATH (not the system PATH, so no admin rights needed).
rem The registry value is read and written unexpanded, so entries that use
rem variables keep them; setx would expand them and cut PATH at 1024 chars.
rem Setting a dummy variable through .NET makes Windows broadcast the change,
rem so terminals opened from now on see the new PATH.
set "WAM_DIR=%~dp0dist"
powershell -NoProfile -Command "try { $d = $env:WAM_DIR; $k = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment'); $old = [string]$k.GetValue('Path', '', 'DoNotExpandEnvironmentNames'); $parts = @($old.Split(';')) -ne ''; if (($parts -replace '\\+$', '') -contains $d) { Write-Host 'Already on your PATH:' $d; exit 0 }; $k.SetValue('Path', (($parts + $d) -join ';'), 'ExpandString'); $k.Close(); [Environment]::SetEnvironmentVariable('WAM_PATH_REFRESH', '1', 'User'); [Environment]::SetEnvironmentVariable('WAM_PATH_REFRESH', $null, 'User'); Write-Host 'Added to your PATH:' $d } catch { Write-Host $_.Exception.Message; exit 1 }" || goto :path_failed
echo Open a new terminal and run: wam --help
exit /b 0

:path_failed
echo.
echo Could not add the folder to PATH. Add it by hand:
echo   Start, "Edit environment variables for your account", Path, Edit, New:
echo   %WAM_DIR%
exit /b 1
