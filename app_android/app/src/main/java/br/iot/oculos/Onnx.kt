package br.iot.oculos

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OnnxValue
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.io.File
import java.nio.FloatBuffer
import java.nio.IntBuffer
import java.nio.LongBuffer

/** Atalhos para o ONNX Runtime. */
object Onnx {
    val env: OrtEnvironment = OrtEnvironment.getEnvironment()

    fun sessao(arquivo: File, threads: Int = 1): OrtSession {
        val opcoes = OrtSession.SessionOptions().apply {
            setIntraOpNumThreads(threads)
            setInterOpNumThreads(1)
            setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
        }
        return env.createSession(arquivo.path, opcoes)
    }

    fun floats(dados: FloatArray, vararg forma: Long): OnnxTensor =
        OnnxTensor.createTensor(env, FloatBuffer.wrap(dados), forma)

    fun longs(dados: LongArray, vararg forma: Long): OnnxTensor =
        OnnxTensor.createTensor(env, LongBuffer.wrap(dados), forma)

    fun ints(dados: IntArray, vararg forma: Long): OnnxTensor =
        OnnxTensor.createTensor(env, IntBuffer.wrap(dados), forma)

    fun escalar(valor: Long): OnnxTensor = OnnxTensor.createTensor(env, valor)

    fun paraFloats(v: OnnxValue): FloatArray {
        val b = (v as OnnxTensor).floatBuffer
        return FloatArray(b.remaining()).also { b.get(it) }
    }

    fun paraLongs(v: OnnxValue): LongArray {
        val b = (v as OnnxTensor).longBuffer
        return LongArray(b.remaining()).also { b.get(it) }
    }

    /** Roda a sessão, entrega o resultado ao bloco e libera entradas e saídas. */
    fun <T> rodar(s: OrtSession, entradas: Map<String, OnnxTensor>, bloco: (OrtSession.Result) -> T): T {
        try {
            s.run(entradas).use { return bloco(it) }
        } finally {
            entradas.values.forEach { it.close() }
        }
    }
}
