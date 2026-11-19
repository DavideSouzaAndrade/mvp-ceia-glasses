package br.iot.oculos

import android.os.Handler
import android.os.Looper
import android.util.Log
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Log do app e estado atual, lidos pela tela e pela notificação. */
object Registro {
    private val linhas = ArrayDeque<String>()
    private val formato = SimpleDateFormat("HH:mm:ss", Locale.US)
    private val principal = Handler(Looper.getMainLooper())
    private val ouvintes = mutableListOf<() -> Unit>()
    var arquivo: File? = null

    @Volatile var status = "Parado"
        private set
    @Volatile var oculosConectados = false
    @Volatile var rodando = false

    fun log(msg: String) {
        Log.i("Oculos", msg)
        val linha = "${formato.format(Date())} $msg"
        synchronized(linhas) {
            linhas.addLast(linha)
            while (linhas.size > 300) linhas.removeFirst()
        }
        try {
            arquivo?.appendText(linha + "\n")
        } catch (_: Exception) {
        }
        avisar()
    }

    fun status(s: String) {
        status = s
        avisar()
    }

    fun texto(): String = synchronized(linhas) { linhas.joinToString("\n") }

    fun ouvir(f: () -> Unit) = synchronized(ouvintes) { ouvintes.add(f) }

    fun esquecer(f: () -> Unit) = synchronized(ouvintes) { ouvintes.remove(f) }

    private fun avisar() {
        principal.post { synchronized(ouvintes) { ouvintes.toList() }.forEach { it() } }
    }
}
