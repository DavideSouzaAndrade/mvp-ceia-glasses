package br.iot.oculos

import java.io.BufferedInputStream
import java.io.BufferedOutputStream
import java.io.DataInputStream
import java.io.DataOutputStream
import java.net.InetSocketAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.text.Normalizer
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.concurrent.thread

/**
 * Servidor dos óculos na porta 5001 (mesmo protocolo de celular/ponte_stream.py).
 * Cada mensagem: 1 byte de tipo, 2 bytes de tamanho (big-endian) e o conteúdo.
 *   óculos -> celular  A: áudio PCM16 16 kHz   B: botão "1"/"0"   S: "22.0;60"
 *   celular -> óculos  E: "ouvindo" | "pensando" | "pronto"   R: texto da resposta
 */
class Ponte(
    private val ww: WakeWord,
    private val vad: Vad,
    private val stt: Parakeet,
    private val llm: Llm,
    private val porta: Int = 5001,
    private val limiar: Float = 0.5f,
) {
    @Volatile private var ativo = true
    private var servidor: ServerSocket? = null
    @Volatile private var cliente: Socket? = null
    private val trabalho = Executors.newSingleThreadExecutor()

    fun iniciar() {
        val s = ServerSocket()
        s.reuseAddress = true
        s.bind(InetSocketAddress(porta))
        servidor = s
        thread(name = "ponte") {
            while (ativo) {
                val sock = try {
                    s.accept()
                } catch (_: Exception) {
                    break
                }
                atender(sock)   // um par de óculos por vez
            }
        }
    }

    fun parar() {
        ativo = false
        try { servidor?.close() } catch (_: Exception) {}
        try { cliente?.close() } catch (_: Exception) {}
        trabalho.shutdownNow()
    }

    private fun atender(sock: Socket) {
        cliente = sock
        sock.tcpNoDelay = true
        Registro.oculosConectados = true
        Registro.log("óculos conectados: ${sock.inetAddress.hostAddress}")
        val entrada = DataInputStream(BufferedInputStream(sock.getInputStream()))
        val saida = DataOutputStream(BufferedOutputStream(sock.getOutputStream()))
        fun enviar(tipo: Char, texto: String) {
            val dados = texto.toByteArray().let { if (it.size > 65535) it.copyOf(65535) else it }
            synchronized(saida) {
                saida.writeByte(tipo.code)
                saida.writeShort(dados.size)
                saida.write(dados)
                saida.flush()
            }
        }
        fun estado(e: String, status: String) {
            Registro.status(status)
            try { enviar('E', e) } catch (_: Exception) {}
        }

        val escuta = Escuta(ww, vad, limiar)
        val ocupado = AtomicBoolean(false)
        var sensor: Triple<String, String, Long>? = null
        var ptt: Amostras? = null

        fun disparar(audio: ShortArray, origem: String) {
            ocupado.set(true)
            estado("pensando", "Pensando...")
            trabalho.execute {
                try {
                    val resposta = responder(audio, sensor, origem)
                    Registro.status("» $resposta")
                    enviar('R', resposta)
                    enviar('E', "pronto")
                } catch (e: Exception) {
                    Registro.log("erro ao responder: $e")
                } finally {
                    escuta.ww.reset()
                    ocupado.set(false)
                }
            }
        }

        try {
            estado("pronto", "Pronto: diga \"hey jarvis\"")
            while (ativo) {
                val tipo = entrada.readUnsignedByte().toChar()
                val tamanho = entrada.readUnsignedShort()
                val dados = ByteArray(tamanho)
                entrada.readFully(dados)
                when (tipo) {
                    'A' -> {
                        val amostras = ShortArray(tamanho / 2)
                        ByteBuffer.wrap(dados).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer().get(amostras)
                        val p = ptt
                        if (p != null) {
                            p.add(amostras)
                        } else if (!ocupado.get()) {
                            for (ev in escuta.alimentar(amostras)) when (ev) {
                                is Evento.Acordou -> {
                                    Registro.log("hey jarvis! (nota %.2f)".format(Locale.US, ev.nota))
                                    estado("ouvindo", "Ouvindo...")
                                }
                                is Evento.SemFala -> {
                                    Registro.log("   ninguém falou depois da wake word")
                                    estado("pronto", "Pronto: diga \"hey jarvis\"")
                                }
                                is Evento.Comando -> {
                                    Registro.log("   fim da fala (${ev.motivo})")
                                    disparar(ev.audio, "wake")
                                }
                            }
                        }
                    }
                    'B' -> {
                        val texto = String(dados)
                        if (texto == "1" && !ocupado.get()) {
                            ptt = Amostras()
                            Registro.log("botão apertado")
                            estado("ouvindo", "Ouvindo (botão)...")
                        } else if (texto == "0" && ptt != null) {
                            val audio = ptt!!.paraArray()
                            ptt = null
                            Registro.log("botão solto")
                            disparar(audio, "botao")
                        }
                    }
                    'S' -> {
                        val partes = String(dados).split(";")
                        if (partes.size == 2) sensor = Triple(partes[0], partes[1], System.currentTimeMillis())
                    }
                }
            }
        } catch (e: Exception) {
            Registro.log("óculos desconectaram (${e.javaClass.simpleName})")
        } finally {
            try { sock.close() } catch (_: Exception) {}
            cliente = null
            Registro.oculosConectados = false
            Registro.status(if (ativo) "Esperando os óculos conectarem" else "Parado")
        }
    }

    private fun responder(audio: ShortArray, sensor: Triple<String, String, Long>?, origem: String): String {
        var pico = 0
        for (v in audio) pico = maxOf(pico, kotlin.math.abs(v.toInt()))
        if (pico < 300) {
            Registro.log("   %.1f s de áudio quase mudo (pico $pico), não transcrevi".format(Locale.US, audio.size / 16000.0))
            return "Não ouvi nada. Confira o microfone."
        }
        val t0 = System.currentTimeMillis()
        val texto = stt.transcrever(audio)
        val t1 = System.currentTimeMillis()
        val pergunta = if (origem == "wake") tirarWakeWord(texto) else texto
        Registro.log("   %.1f s de áudio (pico $pico) -> STT ${t1 - t0} ms: \"$texto\"".format(Locale.US, audio.size / 16000.0))
        if (pergunta.isBlank()) return "Não entendi. Fale de novo."
        var contexto: String? = null
        if (perguntaDoSensor(pergunta)) {
            val valido = sensor != null && System.currentTimeMillis() - sensor.third < 30_000
            contexto = contextoSensor(if (valido) sensor!!.first else null, if (valido) sensor!!.second else null)
            Registro.log("   sensor: $contexto")
        }
        return try {
            val r = llm.perguntar(pergunta, contexto)
            Registro.log("   LLM ${System.currentTimeMillis() - t1} ms: \"$r\"")
            r
        } catch (e: Exception) {
            Registro.log("   LLM falhou: $e")
            "O modelo não respondeu."
        }
    }

    companion object {
        // Palavras (sem acento) que fazem consultar o sensor; inclui grafias em espanhol
        // porque o Parakeet às vezes transcreve assim.
        private val PALAVRAS_SENSOR = listOf(
            "temperatura", "quente", "frio", "fria", "calor", "grau", "umid", "humid",
            "humed", "clima", "abafad", "sensor",
        )

        private fun semAcentos(t: String) =
            Normalizer.normalize(t, Normalizer.Form.NFKD).replace(Regex("\\p{M}"), "").lowercase()

        fun perguntaDoSensor(t: String): Boolean = semAcentos(t).let { s -> PALAVRAS_SENSOR.any { it in s } }

        fun contextoSensor(tempTxt: String?, umidTxt: String?): String {
            val temp = tempTxt?.toDoubleOrNull()
            val umid = umidTxt?.toDoubleOrNull()
            if (temp == null || umid == null) {
                return "O sensor de temperatura e umidade dos óculos não respondeu agora. " +
                    "Diga ao usuário que não conseguiu ler o sensor."
            }
            // O Qwen 1.5B responde melhor perguntas vagas ("tá quente?") com a sensação já pronta.
            val sensacao = when {
                temp < 15 -> "frio"
                temp < 20 -> "fresco"
                temp < 27 -> "agradável"
                temp < 32 -> "quente"
                else -> "muito quente"
            }
            // Respostas prontas: sem elas o Qwen 1.5B dizia "Sim, está quente" a 12 °C.
            // Testado em docs/plano-wake-word-apk.md (de 12 a 35 °C).
            val v = "%.1f".format(Locale.US, temp).replace(".", ",") + " °C"
            val u = "%.0f".format(Locale.US, umid)
            val quente = if (temp >= 27) "Sim, está calor, $v" else "Não, não está calor, $v"
            val frio = when (sensacao) {
                "frio" -> "Sim, está frio, $v"
                "fresco" -> "Está fresco, $v"
                else -> "Não, não está frio, $v"
            }
            return "Medição do sensor DHT11 dos óculos agora: $v e umidade relativa do ar de $u%, " +
                "temperatura $sensacao. Se perguntarem se está quente ou calor, responda: \"$quente.\" " +
                "Se perguntarem se está frio, responda: \"$frio.\" Se perguntarem como está o clima, " +
                "o tempo ou a temperatura, responda: \"Está $sensacao, $v e umidade de $u%.\" Em outras " +
                "perguntas sobre temperatura ou umidade, use essa medição e diga o valor."
        }
    }
}
