"""Testa cada modelo sozinho com arquivos WAV, sem precisar dos óculos.

Uso:
  python testar_modelos.py [opções] arquivo1.wav [arquivo2.wav ...]

  --so=wake,vad,stt,fluxo   testes a rodar (padrão: todos)
  --oww=PASTA               modelos do openWakeWord e do Silero (padrão ~/models/openwakeword)
  --parakeet=PASTA          Parakeet (padrão ~/models/parakeet-tdt-0.6b-v3-int8)
  --llm=URL                 llama-server (padrão http://127.0.0.1:8080/v1/chat/completions)
  --sem-llm                 não chama o LLM no teste de fluxo
  --limiar=0.5              limiar da wake word

O áudio passa pelos modelos em blocos de 512 amostras (32 ms), como virá dos óculos.
Os WAV precisam ser de 16 bits e 16 kHz (mono ou estéreo).
"""
import json
import os
import sys
import time
import urllib.request
import wave

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from escuta import TAXA, Escuta, Vad, WakeWord, tirar_wake_word  # noqa: E402

BLOCO_ESP = 512


def opcao(nome, padrao):
    for a in sys.argv[1:]:
        if a.startswith(f"--{nome}="):
            return a.split("=", 1)[1]
    return padrao


ARQUIVOS = [a for a in sys.argv[1:] if not a.startswith("--")]
TESTES = opcao("so", "wake,vad,stt,fluxo").split(",")
PASTA_OWW = os.path.expanduser(opcao("oww", "~/models/openwakeword"))
PASTA_STT = os.path.expanduser(opcao("parakeet", "~/models/parakeet-tdt-0.6b-v3-int8"))
LLM_URL = opcao("llm", "http://127.0.0.1:8080/v1/chat/completions")
USAR_LLM = "--sem-llm" not in sys.argv
LIMIAR = float(opcao("limiar", "0.5"))
PROMPT_SISTEMA = ("Responda sempre em português do Brasil, mesmo que a pergunta esteja escrita "
                  "em outro idioma. Use no máximo duas frases curtas.")


def ler_wav(caminho):
    with wave.open(caminho) as w:
        if w.getsampwidth() != 2 or w.getframerate() != TAXA:
            raise SystemExit(f"{caminho}: precisa ser 16 bits e 16 kHz")
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        if w.getnchannels() > 1:
            pcm = pcm.reshape(-1, w.getnchannels()).mean(axis=1).astype(np.int16)
    return pcm


def blocos(pcm):
    for i in range(0, len(pcm), BLOCO_ESP):
        yield pcm[i:i + BLOCO_ESP]


def teste_wake(nome, pcm, ww):
    ww.reset()
    ww.ms_gastos = 0.0
    notas = []
    for b in blocos(pcm):
        notas.extend(ww.processar(b))
    notas = np.array(notas)
    deteccoes, ultimo = [], -99.0
    for i, n in enumerate(notas):
        t = (i + 1) * 0.08
        if n >= LIMIAR and t - ultimo > 1.5:
            deteccoes.append(f"{t:.2f}s ({n:.2f})")
            ultimo = t
    dur = len(pcm) / TAXA
    print(f"  wake   max={notas.max():.3f}  detecções={len(deteccoes)} {' '.join(deteccoes)}"
          f"  | CPU {ww.ms_gastos / dur:.1f} ms por s de áudio")


def teste_vad(nome, pcm, vad):
    vad.reset()
    vad.ms_gastos = 0.0
    probs = []
    for b in blocos(pcm):
        probs.extend(vad.processar(b))
    segs, inicio, silencio = [], None, 0
    for i, p in enumerate(probs):
        t = i * BLOCO_ESP / TAXA
        if inicio is None and p >= 0.5:
            inicio, silencio = t, 0
        elif inicio is not None:
            silencio = silencio + 1 if p < 0.35 else 0
            if silencio >= 8:                       # 256 ms de silêncio separa trechos
                segs.append(f"{inicio:.2f}-{t - silencio * 0.032:.2f}")
                inicio = None
    if inicio is not None:
        segs.append(f"{inicio:.2f}-fim")
    dur = len(pcm) / TAXA
    print(f"  vad    fala em: {', '.join(segs) or 'nenhum trecho'}"
          f"  | CPU {vad.ms_gastos / dur:.1f} ms por s de áudio")


_stt = None


def stt():
    global _stt
    if _stt is None:
        import onnx_asr
        import onnxruntime as ort
        op = ort.SessionOptions()
        op.intra_op_num_threads = 4
        t0 = time.time()
        _stt = onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", PASTA_STT, quantization="int8",
                                   sess_options=op, providers=["CPUExecutionProvider"])
        print(f"  (Parakeet carregado em {time.time() - t0:.1f} s)")
    return _stt


def transcrever(pcm):
    t0 = time.perf_counter()
    texto = stt().recognize(pcm.astype(np.float32) / 32768.0, sample_rate=TAXA).strip()
    return texto, (time.perf_counter() - t0) * 1000


def perguntar_llm(pergunta):
    corpo = json.dumps({"messages": [{"role": "system", "content": PROMPT_SISTEMA},
                                     {"role": "user", "content": pergunta}],
                        "max_tokens": 60, "temperature": 0.3}).encode("utf-8")
    req = urllib.request.Request(LLM_URL, corpo, {"Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=60) as r:
        resposta = json.load(r)["choices"][0]["message"]["content"].strip()
    return resposta, (time.perf_counter() - t0) * 1000


def teste_stt(nome, pcm):
    texto, ms = transcrever(pcm)
    print(f"  stt    {ms:.0f} ms para {len(pcm) / TAXA:.1f} s: \"{texto}\"")


def teste_fluxo(nome, pcm, ww, vad):
    escuta = Escuta(ww, vad, limiar=LIMIAR)
    achou = False
    for b in blocos(pcm):
        t_chegada = time.perf_counter()
        for ev in escuta.alimentar(b):
            if ev[0] == "acordou":
                print(f"  fluxo  acordou em {ev[1]:.2f} s (nota {ev[2]:.2f})")
            elif ev[0] == "sem_fala":
                print(f"  fluxo  acordou, mas ninguém falou (até {ev[1]:.2f} s)")
            elif ev[0] == "comando":
                achou = True
                audio, info = ev[1], ev[2]
                texto, ms_stt = transcrever(audio)
                pergunta = tirar_wake_word(texto)
                print(f"  fluxo  fim da fala em {info['t_fim']:.2f} s ({info['motivo']}),"
                      f" comando de {len(audio) / TAXA:.1f} s")
                print(f"         Parakeet {ms_stt:.0f} ms: \"{texto}\" -> pergunta: \"{pergunta}\"")
                if USAR_LLM and pergunta:
                    try:
                        resposta, ms_llm = perguntar_llm(pergunta)
                        print(f"         LLM {ms_llm:.0f} ms: \"{resposta}\"")
                    except OSError as e:
                        print(f"         LLM indisponível ({e}); use --sem-llm")
                total = (time.perf_counter() - t_chegada) * 1000
                print(f"         do fim da fala até a resposta: {total:.0f} ms"
                      " (mais os 0,8 s de silêncio que encerram a fala)")
    if not achou:
        print("  fluxo  nenhum comando completo")


def main():
    if not ARQUIVOS:
        raise SystemExit(__doc__)
    t0 = time.time()
    ww = WakeWord(PASTA_OWW)
    vad = Vad(PASTA_OWW)
    print(f"openWakeWord + Silero carregados em {(time.time() - t0) * 1000:.0f} ms"
          f" (limiar {LIMIAR})")
    for caminho in ARQUIVOS:
        pcm = ler_wav(caminho)
        print(f"\n{os.path.basename(caminho)}  ({len(pcm) / TAXA:.1f} s)")
        if "wake" in TESTES:
            teste_wake(caminho, pcm, ww)
        if "vad" in TESTES:
            teste_vad(caminho, pcm, vad)
        if "stt" in TESTES:
            teste_stt(caminho, pcm)
        if "fluxo" in TESTES:
            teste_fluxo(caminho, pcm, ww, vad)


if __name__ == "__main__":
    main()
