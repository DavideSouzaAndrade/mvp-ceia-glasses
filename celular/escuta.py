"""Escuta contínua dos óculos: wake word ("hey jarvis") e fim da fala.

- Wake word: pipeline do openWakeWord (melspectrograma → embedding → modelo da
  palavra), reescrito só com numpy e onnxruntime, que já estão no Termux.
- Fim da fala: Silero VAD.

Entrada sempre em int16 mono a 16 kHz, em blocos de qualquer tamanho.
"""
import collections
import os
import re
import time

import numpy as np
import onnxruntime as ort

TAXA = 16000
BLOCO_WW = 1280          # 80 ms: passo do openWakeWord
BLOCO_VAD = 512          # 32 ms: passo do Silero a 16 kHz
CONTEXTO_VAD = 64        # o Silero v5 recebe 64 amostras do bloco anterior junto


def _sessao(caminho, threads=1):
    op = ort.SessionOptions()
    op.intra_op_num_threads = threads
    op.inter_op_num_threads = 1
    return ort.InferenceSession(caminho, sess_options=op, providers=["CPUExecutionProvider"])


class WakeWord:
    """Pontua cada bloco de 80 ms. Pontuação perto de 1 = ouviu a wake word."""

    def __init__(self, pasta, modelo="hey_jarvis_v0.1.onnx", threads=1):
        self.mel = _sessao(os.path.join(pasta, "melspectrogram.onnx"), threads)
        self.emb = _sessao(os.path.join(pasta, "embedding_model.onnx"), threads)
        self.ww = _sessao(os.path.join(pasta, modelo), threads)
        entrada = self.ww.get_inputs()[0]
        self.ww_entrada = entrada.name
        self.n_quadros = entrada.shape[1]          # 16 embeddings (~1,3 s)
        self.ms_gastos = 0.0                       # tempo de CPU acumulado
        self.reset()

    def _melspec(self, audio):
        saida = self.mel.run(None, {"input": audio[None, :].astype(np.float32)})[0]
        return saida.reshape(-1, 32) / 10 + 2      # mesma transformação do openWakeWord

    def reset(self):
        """Zera o histórico, como o openWakeWord faz ao iniciar."""
        self.pendente = np.zeros(0, dtype=np.float32)
        self.cauda = np.zeros(0, dtype=np.float32)  # 480 amostras (3 passos) de contexto
        self.mels = np.ones((76, 32), dtype=np.float32)
        # O openWakeWord começa com embeddings de 4 s de ruído e zera as 5 primeiras notas.
        ruido = np.random.default_rng(0).integers(-1000, 1000, TAXA * 4).astype(np.float32)
        m = self._melspec(ruido)
        janelas = np.stack([m[i:i + 76] for i in range(0, m.shape[0] - 75, 8)])[..., None]
        self.feats = self.emb.run(None, {"input_1": janelas.astype(np.float32)})[0].reshape(-1, 96)
        self.n_notas = 0

    def processar(self, amostras):
        """Recebe int16 e devolve uma pontuação para cada bloco de 80 ms completado."""
        t0 = time.perf_counter()
        self.pendente = np.concatenate([self.pendente, amostras.astype(np.float32)])
        notas = []
        while len(self.pendente) >= BLOCO_WW:
            bloco, self.pendente = self.pendente[:BLOCO_WW], self.pendente[BLOCO_WW:]
            entrada = np.concatenate([self.cauda, bloco])
            self.cauda = entrada[-480:]
            self.mels = np.vstack([self.mels, self._melspec(entrada)])[-76:]
            janela = self.mels[None, :, :, None].astype(np.float32)
            emb = self.emb.run(None, {"input_1": janela})[0].reshape(1, 96)
            self.feats = np.vstack([self.feats, emb])[-self.n_quadros:]
            x = self.feats[None].astype(np.float32)
            nota = float(self.ww.run(None, {self.ww_entrada: x})[0].reshape(-1)[0])
            self.n_notas += 1
            notas.append(0.0 if self.n_notas <= 5 else nota)
        self.ms_gastos += (time.perf_counter() - t0) * 1000
        return notas


class Vad:
    """Probabilidade de fala para cada bloco de 32 ms (Silero VAD)."""

    def __init__(self, pasta, threads=1):
        self.s = _sessao(os.path.join(pasta, "silero_vad.onnx"), threads)
        self.sr = np.array(TAXA, dtype=np.int64)
        self.ms_gastos = 0.0
        self.reset()

    def reset(self):
        self.estado = np.zeros((2, 1, 128), dtype=np.float32)
        self.contexto = np.zeros(CONTEXTO_VAD, dtype=np.float32)
        self.pendente = np.zeros(0, dtype=np.float32)

    def processar(self, amostras):
        t0 = time.perf_counter()
        self.pendente = np.concatenate([self.pendente, amostras.astype(np.float32) / 32768.0])
        probs = []
        while len(self.pendente) >= BLOCO_VAD:
            bloco, self.pendente = self.pendente[:BLOCO_VAD], self.pendente[BLOCO_VAD:]
            entrada = np.concatenate([self.contexto, bloco])[None, :]
            saida, self.estado = self.s.run(None, {"input": entrada, "state": self.estado, "sr": self.sr})
            self.contexto = bloco[-CONTEXTO_VAD:]
            probs.append(float(saida.reshape(-1)[0]))
        self.ms_gastos += (time.perf_counter() - t0) * 1000
        return probs


# Como o Parakeet costuma escrever a wake word no começo da transcrição.
_WAKE_NO_TEXTO = re.compile(
    r"^\W*(?:(?:h?ey|h?ei|ai|rei|é)\W+)?(?:d?[jg]h?ar[vb][ie]?s|jar\w*)\b\W*", re.IGNORECASE)


def tirar_wake_word(texto):
    """'Hey Jarvis, qual a capital?' -> 'qual a capital?'"""
    resto = _WAKE_NO_TEXTO.sub("", texto, count=1).strip()
    return resto[:1].upper() + resto[1:] if resto else ""


class Escuta:
    """Máquina de estados: espera a wake word, grava o comando e avisa quando a fala termina.

    alimentar(amostras) devolve uma lista de eventos:
      ("acordou", t_s, nota)       wake word detectada (mostrar "Ouvindo...")
      ("comando", audio, info)     comando pronto (int16, inclui a wake word no começo)
      ("sem_fala", t_s)            acordou, mas ninguém falou depois
    """

    def __init__(self, ww, vad, limiar=0.5, silencio_fim=0.8, espera_inicio=4.0,
                 duracao_max=10.0, pre_roll=1.5, fala_on=0.5, fala_off=0.35):
        self.ww, self.vad = ww, vad
        self.limiar = limiar
        self.blocos_silencio_fim = int(silencio_fim * TAXA / BLOCO_VAD)
        self.espera_inicio = espera_inicio
        self.duracao_max = duracao_max
        self.fala_on, self.fala_off = fala_on, fala_off
        # Guarda o áudio recente para o comando incluir a wake word e o começo da frase.
        self.recente = collections.deque(maxlen=int(pre_roll * TAXA))
        self.t = 0.0                    # segundos de áudio já recebidos
        self._esperar_wake()

    def _esperar_wake(self):
        self.estado = "esperando"
        self.ww.reset()

    def _comecar_comando(self, nota):
        self.estado = "gravando"
        self.comando = list(self.recente)
        self.t_acordou = self.t
        self.nota = nota
        self.vad.reset()
        self.falando = False
        self.historico_vad = collections.deque(maxlen=12)
        self.t_inicio_fala = None
        self.blocos_silencio = 0

    def alimentar(self, amostras):
        amostras = np.asarray(amostras, dtype=np.int16)
        eventos = []
        if self.estado == "esperando":
            for i, nota in enumerate(self.ww.processar(amostras)):
                if nota >= self.limiar:
                    self.recente.extend(amostras.tolist())
                    self.t += len(amostras) / TAXA
                    self._comecar_comando(nota)
                    eventos.append(("acordou", self.t, nota))
                    return eventos
            self.recente.extend(amostras.tolist())
            self.t += len(amostras) / TAXA
            return eventos

        # gravando
        self.comando.extend(amostras.tolist())
        self.recente.extend(amostras.tolist())
        self.t += len(amostras) / TAXA
        for p in self.vad.processar(amostras):
            self.historico_vad.append(p >= self.fala_on)
            if not self.falando:
                # Fala começa com 8 de 12 blocos (~250 ms de fala). Isso ignora o
                # finalzinho do "jarvis" que sobra logo depois da detecção.
                if sum(self.historico_vad) >= 8:
                    self.falando = True
                    self.t_inicio_fala = self.t
                    self.blocos_silencio = 0
            else:
                self.blocos_silencio = self.blocos_silencio + 1 if p < self.fala_off else 0
        duracao = self.t - self.t_acordou
        if self.falando and self.blocos_silencio >= self.blocos_silencio_fim:
            motivo = "silencio"
        elif self.falando and duracao >= self.duracao_max:
            motivo = "tempo_max"
        elif not self.falando and duracao >= self.espera_inicio:
            eventos.append(("sem_fala", self.t))
            self._esperar_wake()
            return eventos
        else:
            return eventos
        audio = np.array(self.comando, dtype=np.int16)
        eventos.append(("comando", audio, {"motivo": motivo, "t_acordou": self.t_acordou,
                                           "t_fim": self.t, "nota": self.nota}))
        self._esperar_wake()
        return eventos
