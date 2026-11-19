package br.iot.oculos

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.TimeUnit

/**
 * Qwen 2.5 1.5B pelo llama-server, que vai dentro do APK (libllama_server.so)
 * e roda como processo filho do app, só em 127.0.0.1.
 */
class Llm(private val ctx: Context, private val modelo: File) {
    private var processo: Process? = null
    private val porta = 8080
    private val log = File(ctx.filesDir, "llama.log")

    @Synchronized
    fun iniciar() {
        if (processo?.isAlive == true) return
        val bin = File(ctx.applicationInfo.nativeLibraryDir, "libllama_server.so")
        // Com a tela apagada a Samsung deixa o app em só 4 núcleos (cpuset "moderate").
        // Mais threads que núcleos trava o llama.cpp (as threads esperam umas pelas outras),
        // por isso 4 threads. Para testar outros valores: files/llama_args.txt (ex.: "-t 3").
        val extra = File(ctx.filesDir, "llama_args.txt").takeIf { it.exists() }
            ?.readText()?.trim()?.split(Regex("\\s+"))?.filter { it.isNotEmpty() } ?: listOf("-t", "4")
        val pb = ProcessBuilder(
            listOf(bin.path, "-m", modelo.path, "--host", "127.0.0.1", "--port", "$porta", "-c", "2048") + extra,
        )
        Registro.log("llama-server ${extra.joinToString(" ")}")
        pb.redirectErrorStream(true)
        pb.redirectOutput(log)
        processo = pb.start()
        val limite = System.currentTimeMillis() + 60_000
        while (System.currentTimeMillis() < limite) {
            if (processo?.isAlive != true) {
                throw IllegalStateException("o llama-server fechou ao iniciar (veja llama.log)")
            }
            if (saudavel()) return
            Thread.sleep(300)
        }
        throw IllegalStateException("o llama-server não respondeu em 60 s")
    }

    private fun saudavel(): Boolean = try {
        val c = URL("http://127.0.0.1:$porta/health").openConnection() as HttpURLConnection
        c.connectTimeout = 500
        c.readTimeout = 500
        val ok = c.responseCode == 200
        c.disconnect()
        ok
    } catch (_: Exception) {
        false
    }

    fun parar() {
        processo?.let {
            it.destroy()
            if (!it.waitFor(2, TimeUnit.SECONDS)) it.destroyForcibly()
        }
        processo = null
    }

    fun perguntar(pergunta: String, contexto: String?): String {
        if (processo?.isAlive != true) {
            Registro.log("llama-server tinha parado; reiniciando")
            iniciar()
        }
        val sistema = PROMPT_SISTEMA + (if (contexto != null) " $contexto" else "")
        val corpo = JSONObject()
            .put(
                "messages", JSONArray()
                    .put(JSONObject().put("role", "system").put("content", sistema))
                    .put(JSONObject().put("role", "user").put("content", pergunta))
            )
            .put("max_tokens", 60)
            .put("temperature", 0.3)
            .toString().toByteArray()
        val c = URL("http://127.0.0.1:$porta/v1/chat/completions").openConnection() as HttpURLConnection
        c.requestMethod = "POST"
        c.doOutput = true
        c.connectTimeout = 2000
        c.readTimeout = 60_000
        c.setRequestProperty("Content-Type", "application/json")
        c.outputStream.use { it.write(corpo) }
        val resposta = c.inputStream.bufferedReader().use { it.readText() }
        c.disconnect()
        return JSONObject(resposta).getJSONArray("choices").getJSONObject(0)
            .getJSONObject("message").getString("content").trim()
    }

    companion object {
        // O Parakeet às vezes transcreve meio em espanhol; o modelo responde sempre em pt-BR.
        const val PROMPT_SISTEMA = "Responda sempre em português do Brasil, mesmo que a pergunta esteja " +
            "escrita em outro idioma. Use no máximo duas frases curtas."
    }
}
