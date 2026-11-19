"""Ponte com escuta contínua: os óculos mandam áudio sem parar e o celular
detecta "hey jarvis", grava o comando até a pessoa parar de falar, transcreve,
pergunta ao Qwen e devolve o texto.

Também mantém o /ask HTTP da ponte.py (porta 5000), para o firmware com botão
continuar funcionando. O Parakeet é carregado uma vez só para os dois.

Protocolo TCP (porta 5001). Cada mensagem: 1 byte de tipo, 2 bytes de tamanho
(big-endian) e o conteúdo.
  óculos -> celular  A: áudio PCM16 mono 16 kHz   B: botão "1"/"0"   S: "22.0;60"
  celular -> óculos  E: "ouvindo" | "pensando" | "pronto"   R: texto da resposta

Uso no Termux:  cd ~/stt && python ponte_stream.py
"""
import os
import socket
import struct
import threading
import time
import urllib.error
from http.server import ThreadingHTTPServer

import numpy as np

import ponte  # carrega o Parakeet e traz o LLM, o sensor e o /ask
from escuta import TAXA, Escuta, Vad, WakeWord, tirar_wake_word

PORTA_STREAM = int(os.environ.get("STREAM_PORTA", 5001))
PASTA_OWW = os.path.expanduser("~/models/openwakeword")
LIMIAR = float(os.environ.get("LIMIAR", 0.5))
log = ponte.log

ww = WakeWord(PASTA_OWW)
vad = Vad(PASTA_OWW)


def enviar(sock, trava, tipo, texto):
    dados = texto.encode("utf-8")[:65535]
    with trava:
        sock.sendall(tipo.encode() + struct.pack(">H", len(dados)) + dados)


def receber_exato(sock, n):
    buf = b""
    while len(buf) < n:
        parte = sock.recv(n - len(buf))
        if not parte:
            raise ConnectionError("óculos desconectaram")
        buf += parte
    return buf


def responder(audio, sensor, origem):
    """Transcreve e pergunta ao LLM. Devolve o texto para a lente."""
    pico = int(np.abs(audio.astype(np.int32)).max()) if len(audio) else 0
    if pico < 300:  # ~-40 dB: microfone mudo ou desligado; o Parakeet inventaria texto
        log(f"   {len(audio) / TAXA:.1f} s de áudio quase mudo (pico {pico}), não transcrevi")
        return "Não ouvi nada. Confira o microfone."
    t0 = time.time()
    texto = ponte.stt.recognize(audio.astype(np.float32) / 32768.0, sample_rate=TAXA).strip()
    t1 = time.time()
    pergunta = tirar_wake_word(texto) if origem == "wake" else texto
    log(f"   {len(audio) / TAXA:.1f} s de áudio (pico {pico}) -> STT {1000 * (t1 - t0):.0f} ms: "
        f"{texto!r} -> pergunta {pergunta!r}")
    if not pergunta:
        return "Não entendi. Fale de novo."
    contexto = None
    if ponte.pergunta_do_sensor(pergunta):
        cab = {}
        if sensor and time.time() - sensor[2] < 30:
            cab = {"X-Temperatura": sensor[0], "X-Umidade": sensor[1]}
        contexto = ponte.contexto_sensor(cab)
        log(f"   sensor: {contexto}")
    try:
        resposta = ponte.perguntar_llm(pergunta, contexto)
    except urllib.error.URLError as e:
        log(f"   llama-server não respondeu: {e}")
        return "O modelo não respondeu (porta 8080)."
    log(f"   LLM {1000 * (time.time() - t1):.0f} ms: {resposta!r}")
    return resposta


def atender(sock, endereco):
    log(f"óculos conectados: {endereco[0]}")
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    trava = threading.Lock()
    escuta = Escuta(ww, vad, limiar=LIMIAR)
    ocupado = threading.Event()        # True enquanto STT + LLM rodam
    sensor = None                      # (temp, umid, quando)
    ptt = None                         # lista de amostras enquanto o botão está apertado

    def processar(audio, origem):
        try:
            enviar(sock, trava, "E", "pensando")
            resposta = responder(audio, sensor, origem)
            enviar(sock, trava, "R", resposta)
            enviar(sock, trava, "E", "pronto")
        except OSError:
            pass
        finally:
            escuta.ww.reset()
            ocupado.clear()

    def disparar(audio, origem):
        ocupado.set()
        threading.Thread(target=processar, args=(audio, origem), daemon=True).start()

    enviar(sock, trava, "E", "pronto")
    try:
        while True:
            tipo, tamanho = struct.unpack(">cH", receber_exato(sock, 3))
            dados = receber_exato(sock, tamanho) if tamanho else b""
            if tipo == b"A":
                amostras = np.frombuffer(dados, dtype="<i2")
                if ptt is not None:
                    ptt.extend(amostras.tolist())
                elif not ocupado.is_set():
                    for ev in escuta.alimentar(amostras):
                        if ev[0] == "acordou":
                            log(f"hey jarvis! (nota {ev[2]:.2f})")
                            enviar(sock, trava, "E", "ouvindo")
                        elif ev[0] == "sem_fala":
                            log("   ninguém falou depois da wake word")
                            enviar(sock, trava, "E", "pronto")
                        elif ev[0] == "comando":
                            log(f"   fim da fala ({ev[2]['motivo']})")
                            disparar(ev[1], "wake")
            elif tipo == b"B":
                if dados == b"1" and not ocupado.is_set():
                    ptt = []
                    log("botão apertado")
                    enviar(sock, trava, "E", "ouvindo")
                elif dados == b"0" and ptt is not None:
                    audio, ptt = np.array(ptt, dtype=np.int16), None
                    log("botão solto")
                    disparar(audio, "botao")
            elif tipo == b"S":
                try:
                    t, u = dados.decode().split(";")
                    sensor = (t, u, time.time())
                except ValueError:
                    pass
    except (ConnectionError, OSError) as e:
        log(f"óculos desconectaram ({e})")
    finally:
        sock.close()


def servidor_stream():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", PORTA_STREAM))
    srv.listen(1)
    log(f"Escuta contínua na porta {PORTA_STREAM} (wake word 'hey jarvis', limiar {LIMIAR})")
    while True:
        sock, endereco = srv.accept()
        # Um par de óculos por vez: atende na mesma thread.
        atender(sock, endereco)


if __name__ == "__main__":
    http = ThreadingHTTPServer(("0.0.0.0", ponte.PORTA), ponte.Ponte)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    log(f"/ask HTTP na porta {ponte.PORTA} (LLM em {ponte.LLM_URL})")
    servidor_stream()
