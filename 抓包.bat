@echo off
chcp 65001 > nul
set PY="C:\Users\yang\AppData\Local\Doubao\User Data\sandbox_runtime\bases\fa694f517e5995233c80a9a8db5212c2\python\python.exe"
set TARGET=%~1
if "%TARGET%"=="" set TARGET=A8A5:2255
echo 正在监听 %TARGET%，请在这 15 秒里晃鼠标、滚滚轮、把左右键都按几下……
%PY% "%~dp0debugtool.py" watchall %TARGET% --seconds 15
echo.
echo 抓包结束。把上面的内容整段复制发给我。
pause
