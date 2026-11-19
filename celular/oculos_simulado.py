"""Óculos simulados no Mac: manda o áudio do microfone do Mac (ou de um WAV) para a
ponte_stream.py do celular, pelo mesmo protocolo que o ESP32 vai usar, e mostra
no terminal o que apareceria na lente.

Só usa a biblioteca padrão; o microfone é lido pelo ffmpeg.

Uso (com o celular no cabo):
  adb forward tcp:5001 tcp:5001
  python3 celular/oculos_simulado.py                 # microfone do Mac
  python3 celular/oculos_simulado.py --wav=x.wav     # arquivo, em tempo real
  opções: --host=127.0.0.1 --porta=5001 --mic=:0 --temp=24.5 --umid=55

Enter = segurar/soltar o "botão" (push-to-talk). Ctrl+C sai.
"""
import array
import math
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import wave

AMOSTRAS = 512                      # 32 ms a 16 kHz, igual ao ESP32


def opcao(nome, padrao):
    for a in sys.argv[1:]:
        if a.startswith(f"--{nome}="):
            return a.split("=", 1)[1]
    return padrao


HOST, PORTA = opcao("host", "127.0.0.1"), int(opcao("porta", "5001"))
WAV, MIC = opcao("wav", None), opcao("mic", ":0")
TEMP, UMID = opcao("temp", "24.5"), opcao("umid", "55")
trava = threading.Lock()
inicio = time.time()


def lente(texto):
    print(f"\r\033[K[{time.time() - inicio:6.1f}s] LENTE │ {texto}", flush=True)


class Medidor:
    """Mostra o nível do microfone numa linha que se atualiza (-60 a 0 dB)."""

    def __init__(self):
        self.pico, self.n, self.zerado_desde, self.avisou = 0, 0, time.time(), False

    def bloco(self, dados):
        amostras = array.array("h", dados)
        pico = max(abs(min(amostras)), max(amostras))
        self.pico = max(self.pico, pico)
        self.n += 1
        if pico > 0:
            self.zerado_desde = time.time()
        elif time.time() - self.zerado_desde > 2 and not self.avisou:
            self.avisou = True
            print("\r\033[K⚠ O microfone está mandando silêncio absoluto (zeros). O macOS faz isso"
                  " quando o app não tem permissão: Ajustes do Sistema > Privacidade e Segurança >"
                  " Microfone > ligue o Terminal e abra o Terminal de novo.", flush=True)
        if self.n % 4 == 0:                      # ~8 vezes por segundo
            db = 20 * math.log10(self.pico / 32768) if self.pico > 0 else -99
            cheio = max(0, min(30, int((db + 60) / 2)))
            print(f"\r\033[Kmic {'█' * cheio}{'·' * (30 - cheio)} {db:5.0f} dB", end="", flush=True)
            self.pico = 0


def enviar(sock, tipo, dados):
    with trava:
        sock.sendall(tipo + struct.pack(">H", len(dados)) + dados)


def receber(sock):
    buf = b""
    while True:
        parte = sock.recv(4096)
        if not parte:
            lente("(celular desconectou)")
            os._exit(1)
        buf += parte
        while len(buf) >= 3:
            tipo, n = struct.unpack(">cH", buf[:3])
            if len(buf) < 3 + n:
                break
            texto, buf = buf[3:3 + n].decode("utf-8", "replace"), buf[3 + n:]
            if tipo == b"E":
                lente({"ouvindo": "Ouvindo...", "pensando": "Pensando...",
                       "pronto": "(diga \"hey jarvis\")"}.get(texto, texto))
            elif tipo == b"R":
                lente(f"» {texto}")


def fonte_de_audio():
    """Gera blocos de 1024 bytes (512 amostras int16) em tempo real."""
    if WAV:
        with wave.open(WAV) as w:
            assert w.getframerate() == 16000 and w.getsampwidth() == 2 and w.getnchannels() == 1
            t = time.time()
            while True:
                bloco = w.readframes(AMOSTRAS)
                if not bloco:
                    break
                yield bloco
                t += AMOSTRAS / 16000
                time.sleep(max(0, t - time.time()))
        silencio = bytes(AMOSTRAS * 2)
        for _ in range(int(3 * 16000 / AMOSTRAS)):  # 3 s de silêncio no fim
            yield silencio
            time.sleep(AMOSTRAS / 16000)
        time.sleep(15)                               # espera a resposta chegar
        return
    cmd = ["ffmpeg", "-loglevel", "error", "-f", "avfoundation", "-i", MIC,
           "-ac", "1", "-ar", "16000", "-f", "s16le", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE)
    while True:
        bloco = proc.stdout.read(AMOSTRAS * 2)
        if len(bloco) < AMOSTRAS * 2:
            raise SystemExit("o ffmpeg parou de mandar áudio (permissão de microfone?)")
        yield bloco


def botao(sock):
    apertado = False
    for _ in sys.stdin:
        apertado = not apertado
        lente("[botão apertado: fale e aperte Enter de novo para soltar]" if apertado
              else "[botão solto]")
        enviar(sock, b"B", b"1" if apertado else b"0")


def main():
    sock = socket.create_connection((HOST, PORTA), timeout=5)
    sock.settimeout(None)
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    print(f"Conectado em {HOST}:{PORTA}. Fale \"hey jarvis\" + pergunta.\n"
          "Botão: aperte Enter uma vez para começar a falar e outra para terminar"
          " (não segure). Ctrl+C sai.")
    if not WAV and not sys.stdin.isatty():
        print("⚠ Sem teclado: rode numa janela própria do Terminal, não com '!' no Claude Code.")
    threading.Thread(target=receber, args=(sock,), daemon=True).start()
    if not WAV:
        threading.Thread(target=botao, args=(sock,), daemon=True).start()
    medidor = None if WAV else Medidor()
    ultimo_sensor = 0.0
    for bloco in fonte_de_audio():
        enviar(sock, b"A", bloco)
        if medidor:
            medidor.bloco(bloco)
        if time.time() - ultimo_sensor > 3:
            enviar(sock, b"S", f"{TEMP};{UMID}".encode())
            ultimo_sensor = time.time()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print()
