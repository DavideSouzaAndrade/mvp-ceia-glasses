#!/bin/sh
# Gera o PDF do relatório: python grafico.py, junta o SVG ao modelo e imprime pelo Edge.
cd "$(dirname "$0")"
python grafico.py
python - <<'P'
s = open('modelo.html', encoding='utf-8').read().replace('{{GRAFICO}}', open('grafico_threads.svg', encoding='utf-8').read())
open('relatorio.html', 'w', encoding='utf-8').write(s)
P
EDGE="/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
"$EDGE" --headless --disable-gpu --no-pdf-header-footer --print-to-pdf="$(pwd -W)/Relatorio_Oculos_HUD_ESP32.pdf" "file:///$(pwd -W)/relatorio.html"
