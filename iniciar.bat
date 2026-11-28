@echo off
setlocal
rem ==================================================================
rem  Simulador ENADE - sobe um servidor local e abre o navegador.
rem  Se existir a pasta ..\ENADE2026 (PDFs das provas), serve a pasta
rem  de cima para que os links "Abrir o PDF" funcionem; senao, serve
rem  so a pasta do simulador. O servidor escuta apenas em 127.0.0.1.
rem  A File System Access API (gravar no CSV) exige http://localhost.
rem ==================================================================
set "PORTA=8000"
set "APP=%~dp0"
set "APP=%APP:~0,-1%"
for %%I in ("%APP%") do set "PASTA_APP=%%~nxI"
if exist "%APP%\..\ENADE2026\" (
  cd /d "%APP%\.."
  set "CAMINHO=%PASTA_APP%/"
) else (
  cd /d "%APP%"
  set "CAMINHO="
)

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
  where python >nul 2>nul && set "PY=python"
)
if not defined PY (
  echo.
  echo  Python nao encontrado. Instale em https://www.python.org/downloads/
  echo  e marque "Add python.exe to PATH" durante a instalacao.
  echo.
  pause
  exit /b 1
)

echo.
echo  Simulador ENADE
echo  Servindo "%CD%" em http://localhost:%PORTA%/%CAMINHO%
echo  Deixe a janela "Servidor ENADE" aberta enquanto estuda; feche-a para encerrar.
echo.
start "Servidor ENADE" /min %PY% -m http.server %PORTA% --bind 127.0.0.1
timeout /t 2 /nobreak >nul
start "" "http://localhost:%PORTA%/%CAMINHO%"
endlocal
