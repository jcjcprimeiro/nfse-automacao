#!/bin/bash
# Ensaio do robô no seu WhatsApp, no Mac ou Linux: instala, pergunta os dados da Z-API e liga tudo.
# Uso: bash ensaio.sh            (bash ensaio.sh --refazer para responder as perguntas de novo)
set -e
cd "$(dirname "$0")"
PY=""
for p in python3.13 python3.12; do
  if command -v "$p" >/dev/null 2>&1; then PY="$p"; break; fi
done
if [ -z "$PY" ]; then
  echo "Falta o Python 3.13. Baixe o instalador para o seu computador, instale e rode este comando de novo:"
  echo "https://www.python.org/downloads/release/python-31317/"
  exit 1
fi
if [ ! -f .venv/pronto ] || [ requirements.txt -nt .venv/pronto ]; then
  echo "Instalando o sistema (cerca de 1 minuto)..."
  "$PY" -m venv .venv
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  touch .venv/pronto
fi
exec .venv/bin/python ensaio.py "$@"
