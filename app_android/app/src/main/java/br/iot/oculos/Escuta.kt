package br.iot.oculos

import ai.onnxruntime.TensorInfo
import java.io.File

/*
 * Escuta contínua: wake word (openWakeWord, "hey jarvis") e fim da fala (Silero VAD).
 * Porte direto de celular/escuta.py. Áudio sempre int16 mono a 16 kHz.
 */

const val TAXA = 16000

/** Pontua cada bloco de 80 ms; perto de 1 = ouviu a wake word. */
class WakeWord(pasta: File, modelo: String = "hey_jarvis_v0.1.onnx") {
    private val mel = Onnx.sessao(File(pasta, "melspectrogram.onnx"))
    private val emb = Onnx.sessao(File(pasta, "embedding_model.onnx"))
    private val ww = Onnx.sessao(File(pasta, modelo))
    private val wwEntrada = ww.inputNames.first()
    private val nQuadros = (ww.inputInfo[wwEntrada]!!.info as TensorInfo).shape[1].toInt()
    private var pendente = FloatArray(0)
    private var cauda = FloatArray(0)            // 480 amostras (3 passos) de contexto
    private val mels = ArrayDeque<FloatArray>()  // últimos 76 quadros de 32
    private val feats = ArrayDeque<FloatArray>() // últimos 16 embeddings de 96
    private var nNotas = 0

    init {
        reset()
    }

    private fun melspec(audio: FloatArray): List<FloatArray> {
        val saida = Onnx.rodar(mel, mapOf("input" to Onnx.floats(audio, 1, audio.size.toLong()))) {
            Onnx.paraFloats(it[0])
        }
        // Mesma transformação do openWakeWord: x/10 + 2.
        return List(saida.size / 32) { i -> FloatArray(32) { j -> saida[i * 32 + j] / 10f + 2f } }
    }

    private fun embedding(janela: List<FloatArray>): FloatArray {
        val x = FloatArray(76 * 32)
        janela.forEachIndexed { i, linha -> linha.copyInto(x, i * 32) }
        return Onnx.rodar(emb, mapOf("input_1" to Onnx.floats(x, 1, 76, 32, 1))) { Onnx.paraFloats(it[0]) }
    }

    /** Começa como o openWakeWord: embeddings de 4 s de ruído e as 5 primeiras notas zeradas. */
    fun reset() {
        pendente = FloatArray(0)
        cauda = FloatArray(0)
        mels.clear()
        repeat(76) { mels.addLast(FloatArray(32) { 1f }) }
        val rnd = java.util.Random(0)
        val m = melspec(FloatArray(TAXA * 4) { (rnd.nextInt(2000) - 1000).toFloat() })
        feats.clear()
        var i = 0
        while (i + 76 <= m.size) {
            feats.addLast(embedding(m.subList(i, i + 76)))
            i += 8
        }
        while (feats.size > nQuadros) feats.removeFirst()
        nNotas = 0
    }

    fun processar(amostras: ShortArray): List<Float> {
        pendente += FloatArray(amostras.size) { amostras[it].toFloat() }
        val notas = ArrayList<Float>()
        while (pendente.size >= 1280) {
            val bloco = pendente.copyOfRange(0, 1280)
            pendente = pendente.copyOfRange(1280, pendente.size)
            val entrada = cauda + bloco
            cauda = entrada.copyOfRange(maxOf(0, entrada.size - 480), entrada.size)
            melspec(entrada).forEach { mels.addLast(it) }
            while (mels.size > 76) mels.removeFirst()
            feats.addLast(embedding(mels.toList()))
            while (feats.size > nQuadros) feats.removeFirst()
            val x = FloatArray(nQuadros * 96)
            feats.forEachIndexed { k, f -> f.copyInto(x, k * 96) }
            val nota = Onnx.rodar(ww, mapOf(wwEntrada to Onnx.floats(x, 1, nQuadros.toLong(), 96))) {
                Onnx.paraFloats(it[0])[0]
            }
            nNotas++
            notas.add(if (nNotas <= 5) 0f else nota)
        }
        return notas
    }
}

/** Probabilidade de fala para cada bloco de 32 ms (Silero VAD v5). */
class Vad(pasta: File) {
    private val s = Onnx.sessao(File(pasta, "silero_vad.onnx"))
    private var estado = FloatArray(2 * 128)
    private var contexto = FloatArray(64)
    private var pendente = FloatArray(0)

    fun reset() {
        estado = FloatArray(2 * 128)
        contexto = FloatArray(64)
        pendente = FloatArray(0)
    }

    fun processar(amostras: ShortArray): List<Float> {
        pendente += FloatArray(amostras.size) { amostras[it] / 32768f }
        val probs = ArrayList<Float>()
        while (pendente.size >= 512) {
            val bloco = pendente.copyOfRange(0, 512)
            pendente = pendente.copyOfRange(512, pendente.size)
            val entrada = contexto + bloco
            val (p, novo) = Onnx.rodar(
                s, mapOf(
                    "input" to Onnx.floats(entrada, 1, entrada.size.toLong()),
                    "state" to Onnx.floats(estado, 2, 1, 128),
                    "sr" to Onnx.escalar(TAXA.toLong()),
                )
            ) { Pair(Onnx.paraFloats(it.get("output").get())[0], Onnx.paraFloats(it.get("stateN").get())) }
            estado = novo
            contexto = bloco.copyOfRange(512 - 64, 512)
            probs.add(p)
        }
        return probs
    }
}

/** Vetor de amostras que cresce. */
class Amostras(capacidade: Int = TAXA * 4) {
    private var dados = ShortArray(capacidade)
    var tamanho = 0
        private set

    fun add(a: ShortArray) {
        if (tamanho + a.size > dados.size) dados = dados.copyOf(maxOf(dados.size * 2, tamanho + a.size))
        a.copyInto(dados, tamanho)
        tamanho += a.size
    }

    fun paraArray(): ShortArray = dados.copyOf(tamanho)
}

/** Guarda só os últimos N amostras. */
class Anel(private val n: Int) {
    private val dados = ShortArray(n)
    private var pos = 0
    private var cheio = 0

    fun add(a: ShortArray) {
        for (v in a) {
            dados[pos] = v
            pos = (pos + 1) % n
        }
        cheio = minOf(n, cheio + a.size)
    }

    fun tudo(): ShortArray = ShortArray(cheio) { dados[(pos - cheio + it + n) % n] }
}

sealed class Evento {
    data class Acordou(val t: Double, val nota: Float) : Evento()
    class Comando(val audio: ShortArray, val motivo: String, val nota: Float) : Evento()
    data class SemFala(val t: Double) : Evento()
}

/** Espera a wake word, grava o comando e avisa quando a fala termina. */
class Escuta(
    val ww: WakeWord,
    private val vad: Vad,
    private val limiar: Float = 0.5f,
    silencioFim: Double = 0.8,
    private val esperaInicio: Double = 4.0,
    private val duracaoMax: Double = 10.0,
    preRoll: Double = 1.5,
    private val falaOn: Float = 0.5f,
    private val falaOff: Float = 0.35f,
) {
    private val blocosSilencioFim = (silencioFim * TAXA / 512).toInt()
    private val recente = Anel((preRoll * TAXA).toInt())   // inclui a wake word e o começo da frase
    private var t = 0.0
    private var gravando = false
    private var comando = Amostras()
    private var tAcordou = 0.0
    private var nota = 0f
    private var falando = false
    private val historico = ArrayDeque<Boolean>()
    private var blocosSilencio = 0

    init {
        esperarWake()
    }

    private fun esperarWake() {
        gravando = false
        ww.reset()
    }

    private fun comecarComando(n: Float) {
        gravando = true
        comando = Amostras()
        comando.add(recente.tudo())
        tAcordou = t
        nota = n
        vad.reset()
        falando = false
        historico.clear()
        blocosSilencio = 0
    }

    fun alimentar(a: ShortArray): List<Evento> {
        val eventos = ArrayList<Evento>()
        if (!gravando) {
            for (n in ww.processar(a)) {
                if (n >= limiar) {
                    recente.add(a)
                    t += a.size.toDouble() / TAXA
                    comecarComando(n)
                    eventos.add(Evento.Acordou(t, n))
                    return eventos
                }
            }
            recente.add(a)
            t += a.size.toDouble() / TAXA
            return eventos
        }
        comando.add(a)
        recente.add(a)
        t += a.size.toDouble() / TAXA
        for (p in vad.processar(a)) {
            historico.addLast(p >= falaOn)
            if (historico.size > 12) historico.removeFirst()
            if (!falando) {
                // ~250 ms de fala: ignora o finalzinho do "jarvis" logo depois da detecção.
                if (historico.count { it } >= 8) {
                    falando = true
                    blocosSilencio = 0
                }
            } else {
                blocosSilencio = if (p < falaOff) blocosSilencio + 1 else 0
            }
        }
        val duracao = t - tAcordou
        val motivo = when {
            falando && blocosSilencio >= blocosSilencioFim -> "silêncio"
            falando && duracao >= duracaoMax -> "tempo máximo"
            !falando && duracao >= esperaInicio -> {
                eventos.add(Evento.SemFala(t))
                esperarWake()
                return eventos
            }
            else -> return eventos
        }
        eventos.add(Evento.Comando(comando.paraArray(), motivo, nota))
        esperarWake()
        return eventos
    }
}

/** "Hey Jarvis, qual a capital?" -> "Qual a capital?" */
private val WAKE_NO_TEXTO = Regex(
    """^\W*(?:(?:h?ey|h?ei|ai|rei|é)\W+)?(?:d?[jg]h?ar[vb][ie]?s|jar\w*)\b\W*""",
    RegexOption.IGNORE_CASE,
)

fun tirarWakeWord(texto: String): String {
    val resto = WAKE_NO_TEXTO.replaceFirst(texto, "").trim()
    return resto.replaceFirstChar { it.uppercase() }
}
