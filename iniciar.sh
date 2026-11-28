#!/usr/bin/env bash
# ==================================================================
#  Simulador ENADE - sobe um servidor local e abre o navegador
#  (Linux e macOS). Equivalente ao iniciar.bat do Windows.
#  Uso:  ./iniciar.sh        (ou: bash iniciar.sh)
#  Se existir a pasta ../ENADE2026 (PDFs das provas), serve a pasta
#  de cima para que os links "Abrir o PDF" funcionem; senão, serve
#  só a pasta do simulador. O servidor escuta apenas em 127.0.0.1.
# ==================================================================
set -e
PORTA="${PORTA:-8000}"
APP="$(cd "$(dirname "$0")" && pwd)"
PASTA_APP="$(basename "$APP")"

if [ -d "$APP/../ENADE2026" ]; then
  cd "$APP/.."
  CAMINHO="$PASTA_APP/"
else
  cd "$APP"
  CAMINHO=""
fi

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo "Python não encontrado. Instale o Python 3 (python.org, ou pelo gerenciador de pacotes)."
  exit 1
fi

URL="http://localhost:$PORTA/$CAMINHO"
echo "Simulador ENADE"
echo "Servindo \"$PWD\" em $URL"
echo "Deixe este terminal aberto enquanto estuda; Ctrl+C encerra."

# abre o navegador depois que o servidor sobe
( sleep 1
  if [ "$(uname)" = "Darwin" ]; then open "$URL"                              # macOS
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$URL" >/dev/null 2>&1 \
       || echo "Abra $URL no navegador."                                       # Linux
  else echo "Abra $URL no navegador."; fi ) &

exec "$PY" -m http.server "$PORTA" --bind 127.0.0.1
