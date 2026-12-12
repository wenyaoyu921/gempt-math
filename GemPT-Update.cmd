@echo off
setlocal
pushd "%~dp0" || exit /b 1
python launch.py --update --install --open
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
