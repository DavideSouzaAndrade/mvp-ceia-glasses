package br.iot.oculos

import java.io.File

/**
 * Fala -> texto com o Parakeet TDT 0.6B v3 (int8), mesmos arquivos do onnx-asr:
 * nemo128.onnx (mel) -> encoder -> decoder_joint em laço TDT guloso.
 * Conferido contra o onnx-asr em celular/ (mesmas transcrições).
 */
class Parakeet(pasta: File, threads: Int = 4) {
    private val pre = Onnx.sessao(File(pasta, "nemo128.onnx"), threads)
    private val enc = Onnx.sessao(File(pasta, "encoder-model.int8.onnx"), threads)
    private val dec = Onnx.sessao(File(pasta, "decoder_joint-model.int8.onnx"), threads)
    private val vocab: Array<String>
    private val blank: Int

    init {
        val m = HashMap<Int, String>()
        File(pasta, "vocab.txt").forEachLine { linha ->
            val i = linha.lastIndexOf(' ')
            if (i > 0) m[linha.substring(i + 1).toInt()] = linha.substring(0, i).replace('▁', ' ')
        }
        vocab = Array(m.size) { m[it] ?: "" }
        blank = vocab.indexOf("<blk>")
    }

    fun transcrever(pcm: ShortArray): String {
        val x = FloatArray(pcm.size) { pcm[it] / 32768f }

        // 1. Melspectrograma: [1, 128, T]
        val (feats, nQuadros, flen) = Onnx.rodar(
            pre, mapOf(
                "waveforms" to Onnx.floats(x, 1, x.size.toLong()),
                "waveforms_lens" to Onnx.longs(longArrayOf(x.size.toLong()), 1),
            )
        ) {
            val f = Onnx.paraFloats(it.get("features").get())
            Triple(f, f.size / 128, Onnx.paraLongs(it.get("features_lens").get())[0])
        }

        // 2. Encoder: [1, 1024, Te]
        val (e, te, elen) = Onnx.rodar(
            enc, mapOf(
                "audio_signal" to Onnx.floats(feats, 1, 128, nQuadros.toLong()),
                "length" to Onnx.longs(longArrayOf(flen), 1),
            )
        ) {
            val o = Onnx.paraFloats(it.get("outputs").get())
            Triple(o, o.size / 1024, Onnx.paraLongs(it.get("encoded_lengths").get())[0].toInt())
        }

        // 3. Decodificação TDT: a cada passo, um token (ou branco) e quantos quadros pular.
        var s1 = FloatArray(2 * 640)
        var s2 = FloatArray(2 * 640)
        val tokens = ArrayList<Int>()
        var t = 0
        var emitidos = 0
        val quadro = FloatArray(1024)
        while (t < elen) {
            for (d in 0 until 1024) quadro[d] = e[d * te + t]
            val ultimo = if (tokens.isEmpty()) blank else tokens.last()
            val r = Onnx.rodar(
                dec, mapOf(
                    "encoder_outputs" to Onnx.floats(quadro.copyOf(), 1, 1024, 1),
                    "targets" to Onnx.ints(intArrayOf(ultimo), 1, 1),
                    "target_length" to Onnx.ints(intArrayOf(1), 1),
                    "input_states_1" to Onnx.floats(s1, 2, 1, 640),
                    "input_states_2" to Onnx.floats(s2, 2, 1, 640),
                )
            ) {
                Triple(
                    Onnx.paraFloats(it.get("outputs").get()),
                    Onnx.paraFloats(it.get("output_states_1").get()),
                    Onnx.paraFloats(it.get("output_states_2").get()),
                )
            }
            val saida = r.first
            val token = argmax(saida, 0, vocab.size)
            val passo = argmax(saida, vocab.size, saida.size) - vocab.size
            if (token != blank) {
                s1 = r.second
                s2 = r.third
                tokens.add(token)
                emitidos++
            }
            if (passo > 0) {
                t += passo
                emitidos = 0
            } else if (token == blank || emitidos == 10) {
                t += 1
                emitidos = 0
            }
        }
        val texto = tokens.joinToString("") { vocab[it] }
        // Mesmo ajuste de espaços do onnx-asr.
        return ESPACOS.replace(texto) { if (it.groups[1] != null) " " else "" }.trim()
    }

    private fun argmax(v: FloatArray, de: Int, ate: Int): Int {
        var melhor = de
        for (i in de + 1 until ate) if (v[i] > v[melhor]) melhor = i
        return melhor
    }

    companion object {
        private val ESPACOS = Regex("""\A\s|\s\B|(\s)\b""")
    }
}
