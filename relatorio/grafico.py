# Gera o SVG da Figura 3 (STT + LLM por pergunta, tela apagada). Valores: docs/plano-wake-word-apk.md.
dados = {
    "-t 4": [(448, 1220), (353, 1937), (1341, 498), (387, 450)],
    "-t 3": [(425, 1607), (396, 2589), (409, 825), (402, 484)],
}
W, H = 640, 270
x0, y0, h = 60, 225, 170          # origem e altura útil (3000 ms)
esc = h / 3000
partes = [f'<svg viewBox="0 0 {W} {H}" xmlns="http://www.w3.org/2000/svg" font-family="Segoe UI, Arial, sans-serif" role="img" '
          f'aria-label="Tempo de STT mais LLM por pergunta, com a tela apagada, para 4 e 3 threads">']
for ms in (0, 1000, 2000, 3000):
    y = y0 - ms * esc
    partes.append(f'<line x1="{x0}" y1="{y}" x2="{W-10}" y2="{y}" stroke="#d9d9d9" stroke-width="1"/>'
                  f'<text x="{x0-6}" y="{y+4}" font-size="11" text-anchor="end" fill="#555">{ms/1000:g} s</text>')
x = x0 + 18
for nome, qs in dados.items():
    ini = x
    for i, (stt, llm) in enumerate(qs):
        hs, hl = stt * esc, llm * esc
        partes.append(f'<rect x="{x}" y="{y0-hs}" width="40" height="{hs}" fill="#2b6cb0"/>')
        partes.append(f'<rect x="{x}" y="{y0-hs-hl}" width="40" height="{hl}" fill="#dd8a2e"/>')
        partes.append(f'<text x="{x+20}" y="{y0-hs-hl-5}" font-size="11" text-anchor="middle" fill="#222">'
                      f'{format((stt+llm)/1000, '.2f').replace('.', ',')}</text>')
        partes.append(f'<text x="{x+20}" y="{y0+14}" font-size="11" text-anchor="middle" fill="#555">P{i+1}</text>')
        x += 52
    media = sum(a + b for a, b in qs) / len(qs) / 1000
    partes.append(f'<text x="{(ini+x-12)/2}" y="{y0+34}" font-size="12" font-weight="600" text-anchor="middle" '
                  f'fill="#222">llama-server {nome} (média {format(media, '.2f').replace('.', ',')} s)</text>')
    x += 38
partes.append(f'<rect x="{W-190}" y="12" width="12" height="12" fill="#2b6cb0"/>'
              f'<text x="{W-172}" y="22" font-size="12" fill="#222">STT (Parakeet)</text>'
              f'<rect x="{W-190}" y="32" width="12" height="12" fill="#dd8a2e"/>'
              f'<text x="{W-172}" y="42" font-size="12" fill="#222">LLM (Qwen2.5-1.5B)</text>')
partes.append('</svg>')
open('grafico_threads.svg', 'w', encoding='utf-8').write('\n'.join(partes))
print('ok')
