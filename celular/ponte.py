#!/usr/bin/env python
"""Ponte do oculos: recebe o audio do ESP32, transcreve com o Parakeet e pergunta ao Qwen.

Roda no Termux do celular, com o llama-server ja aberto em outra sessao (porta 8080):
    python ~/stt/ponte.py

Porta 5000 (a mesma que o firmware oculos_ptt usa):
  POST /ask   corpo = WAV 16 bits mono (16 kHz)  -> texto da resposta do LLM (text/plain)
  POST /stt   corpo = WAV                        -> so a transcricao
  GET  /      "ponte ok"

Sensor: o ESP32 manda a leitura do DHT nos cabecalhos X-Temperatura e X-Umidade.
Quando a pergunta fala de temperatura, calor, frio ou umidade, a leitura entra no
prompt do LLM e ele responde com os valores do sensor.

O ultimo audio recebido fica salvo em ~/stt/ultimo.wav (bom para ouvir o microfone).
"""
import io
import json
import os
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import wave
import warnings
from http.server import BaseHTTPRequestHandler, HTTPServer

warnings.filterwarnings("ignore")  # aviso "Unsupported platform (android)" do onnxruntime
import numpy as np
import onnx_asr
import onnxruntime as ort

# ================= CONFIGURAR =================
PORTA = int(os.environ.get("PONTE_PORTA", 5000))
LLM_URL = os.environ.get("LLM_URL", "http://127.0.0.1:8080/v1/chat/completions")
MODELO_STT = os.path.expanduser("~/models/parakeet-tdt-0.6b-v3-int8")
THREADS_STT = 4
MAX_TOKENS = 60
# O Parakeet detecta o idioma sozinho e as vezes escreve a pergunta meio em espanhol.
PROMPT_SISTEMA = ("Responda sempre em português do Brasil, mesmo que a pergunta esteja escrita "
                  "em outro idioma. Use no máximo duas frases curtas.")
ULTIMO_WAV = os.path.expanduser("~/stt/ultimo.wav")
# Palavras (sem acento) que fazem a ponte consultar o sensor. Inclui grafias em
# espanhol porque o Parakeet as vezes transcreve assim.
PALAVRAS_SENSOR = ("temperatura", "quente", "frio", "fria", "calor", "grau", "umid", "humid",
                   "humed", "clima", "abafad", "sensor")
# ==============================================


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


opcoes = ort.SessionOptions()
opcoes.intra_op_num_threads = THREADS_STT
t0 = time.time()
stt = onnx_asr.load_model(
    "nemo-parakeet-tdt-0.6b-v3",
    MODELO_STT,
    quantization="int8",
    sess_options=opcoes,
    providers=["CPUExecutionProvider"],
)
log(f"Parakeet carregado em {time.time() - t0:.1f} s")


def ler_wav(dados):
    with wave.open(io.BytesIO(dados)) as w:
        if w.getsampwidth() != 2:
            raise ValueError("o WAV precisa ser de 16 bits")
        canais, taxa = w.getnchannels(), w.getframerate()
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    if canais > 1:
        pcm = pcm.reshape(-1, canais).mean(axis=1)
    return pcm.astype(np.float32) / 32768.0, taxa


def sem_acentos(texto):
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def pergunta_do_sensor(texto):
    t = sem_acentos(texto)
    return any(p in t for p in PALAVRAS_SENSOR)


def contexto_sensor(cabecalhos):
    try:
        temp = float(cabecalhos.get("X-Temperatura"))
        umid = float(cabecalhos.get("X-Umidade"))
    except (TypeError, ValueError):
        return ("O sensor de temperatura e umidade dos óculos não respondeu agora. "
                "Diga ao usuário que não conseguiu ler o sensor.")
    # O Qwen 1.5B responde melhor perguntas vagas ("ta quente?") com a sensacao ja pronta.
    sensacao = ("frio" if temp < 15 else "fresco" if temp < 20 else "agradável" if temp < 27
                else "quente" if temp < 32 else "muito quente")
    # Respostas prontas: sem elas o Qwen 1.5B dizia "Sim, está quente" a 12 °C.
    v = f"{temp:.1f}".replace(".", ",") + " °C"
    u = f"{umid:.0f}"
    quente = f"Sim, está calor, {v}" if temp >= 27 else f"Não, não está calor, {v}"
    frio = (f"Sim, está frio, {v}" if sensacao == "frio" else f"Está fresco, {v}" if sensacao == "fresco"
            else f"Não, não está frio, {v}")
    return (f"Medição do sensor DHT11 dos óculos agora: {v} e umidade relativa do ar de {u}%, "
            f"temperatura {sensacao}. Se perguntarem se está quente ou calor, responda: \"{quente}.\" "
            f"Se perguntarem se está frio, responda: \"{frio}.\" Se perguntarem como está o clima, "
            f"o tempo ou a temperatura, responda: \"Está {sensacao}, {v} e umidade de {u}%.\" Em outras "
            "perguntas sobre temperatura ou umidade, use essa medição e diga o valor.")


def perguntar_llm(pergunta, contexto=None):
    sistema = PROMPT_SISTEMA + (" " + contexto if contexto else "")
    corpo = json.dumps({
        "messages": [
            {"role": "system", "content": sistema},
            {"role": "user", "content": pergunta},
        ],
        "max_tokens": MAX_TOKENS,
        "temperature": 0.3,
    }).encode("utf-8")
    req = urllib.request.Request(LLM_URL, corpo, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)["choices"][0]["message"]["content"].strip()


class Ponte(BaseHTTPRequestHandler):
    def responder(self, codigo, texto, extra=None):
        corpo = texto.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        for nome, valor in (extra or {}).items():
            self.send_header(nome, valor)
        self.end_headers()
        self.wfile.write(corpo)

    def do_GET(self):
        self.responder(200, "ponte ok\n")

    def do_POST(self):
        caminho = urllib.parse.urlparse(self.path).path
        if caminho not in ("/ask", "/stt"):
            return self.responder(404, "use /ask ou /stt\n")
        try:
            dados = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            with open(ULTIMO_WAV, "wb") as f:
                f.write(dados)
            t0 = time.time()
            audio, taxa = ler_wav(dados)
            texto = stt.recognize(audio, sample_rate=taxa).strip()
            t1 = time.time()
            pico = float(np.abs(audio).max()) if len(audio) else 0.0
            log(f"[{self.client_address[0]}] {len(audio) / taxa:.1f} s de audio (pico {pico:.2f}) "
                f"-> STT {1000 * (t1 - t0):.0f} ms: {texto!r}")
            cabecalhos = {"X-Transcricao": urllib.parse.quote(texto), "X-STT-ms": str(round(1000 * (t1 - t0)))}
            if caminho == "/stt":
                return self.responder(200, texto, cabecalhos)
            if not texto:
                return self.responder(200, "Nao entendi. Segure BOOT e fale de novo.", cabecalhos)
            contexto = contexto_sensor(self.headers) if pergunta_do_sensor(texto) else None
            if contexto:
                log(f"   sensor: {contexto}")
            resposta = perguntar_llm(texto, contexto)
            t2 = time.time()
            log(f"   LLM {1000 * (t2 - t1):.0f} ms: {resposta!r}")
            cabecalhos["X-LLM-ms"] = str(round(1000 * (t2 - t1)))
            self.responder(200, resposta, cabecalhos)
        except urllib.error.URLError as e:
            log(f"   llama-server nao respondeu: {e}")
            self.responder(502, "llama-server nao respondeu (porta 8080)")
        except Exception as e:
            log(f"   erro: {e!r}")
            self.responder(400, f"erro: {e}")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    log(f"Ponte ouvindo na porta {PORTA} (LLM em {LLM_URL})")
    HTTPServer(("0.0.0.0", PORTA), Ponte).serve_forever()
