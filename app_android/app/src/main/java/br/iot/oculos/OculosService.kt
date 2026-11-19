package br.iot.oculos

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.IBinder
import android.os.PowerManager
import java.io.File
import kotlin.concurrent.thread

/**
 * Serviço em primeiro plano: mantém tudo rodando com a tela apagada e o celular no bolso.
 * Sem ele, o Android corta até a rede local do app quando ele sai da tela.
 */
class OculosService : Service() {
    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null
    private var llm: Llm? = null
    private var ponte: Ponte? = null
    private val atualizar: () -> Unit = { mostrar(Registro.status) }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == PARAR) {
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }
        criarCanal()
        startForeground(ID, notificacao("Carregando os modelos..."), ServiceInfo.FOREGROUND_SERVICE_TYPE_CONNECTED_DEVICE)
        if (!Registro.rodando) {
            Registro.rodando = true
            Registro.ouvir(atualizar)
            wakeLock = (getSystemService(POWER_SERVICE) as PowerManager)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "oculos:servico").apply { acquire() }
            @Suppress("DEPRECATION")
            wifiLock = (applicationContext.getSystemService(WIFI_SERVICE) as WifiManager)
                .createWifiLock(WifiManager.WIFI_MODE_FULL_LOW_LATENCY, "oculos:wifi").apply { acquire() }
            thread(name = "carregar") { carregar() }
        }
        return START_STICKY
    }

    private fun carregar() {
        try {
            val modelos = File(filesDir, "models")
            val gguf = File(modelos, "qwen2.5-1.5b-instruct-q4_k_m.gguf")
            val oww = File(modelos, "openwakeword")
            val parakeet = File(modelos, "parakeet")
            val faltando = listOf(
                gguf, File(oww, "hey_jarvis_v0.1.onnx"), File(oww, "silero_vad.onnx"),
                File(parakeet, "encoder-model.int8.onnx"),
            ).filter { !it.exists() }
            if (faltando.isNotEmpty()) {
                Registro.log("faltam modelos: ${faltando.joinToString { it.path }}")
                Registro.status("Faltam modelos (veja o log)")
                return
            }
            var t0 = System.currentTimeMillis()
            Registro.status("Iniciando o Qwen...")
            llm = Llm(this, gguf).also { it.iniciar() }
            Registro.log("Qwen pronto em ${System.currentTimeMillis() - t0} ms")
            t0 = System.currentTimeMillis()
            Registro.status("Carregando wake word, VAD e Parakeet...")
            val ww = WakeWord(oww)
            val vad = Vad(oww)
            val stt = Parakeet(parakeet)
            Registro.log("wake word, VAD e Parakeet prontos em ${System.currentTimeMillis() - t0} ms")
            ponte = Ponte(ww, vad, stt, llm!!).also { it.iniciar() }
            Registro.log("esperando os óculos na porta 5001")
            Registro.status("Esperando os óculos conectarem")
        } catch (e: Throwable) {
            Registro.log("erro ao iniciar: $e")
            Registro.status("Erro: ${e.message}")
        }
    }

    override fun onDestroy() {
        Registro.esquecer(atualizar)
        ponte?.parar()
        llm?.parar()
        wifiLock?.takeIf { it.isHeld }?.release()
        wakeLock?.takeIf { it.isHeld }?.release()
        Registro.rodando = false
        Registro.oculosConectados = false
        Registro.log("serviço parado")
        Registro.status("Parado")
        super.onDestroy()
    }

    private fun criarCanal() {
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CANAL, "Óculos IA", NotificationManager.IMPORTANCE_LOW))
    }

    private fun notificacao(texto: String): Notification {
        val abrir = PendingIntent.getActivity(
            this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE,
        )
        val parar = PendingIntent.getService(
            this, 1, Intent(this, OculosService::class.java).setAction(PARAR), PendingIntent.FLAG_IMMUTABLE,
        )
        return Notification.Builder(this, CANAL)
            .setSmallIcon(R.drawable.notificacao)
            .setContentTitle(if (Registro.oculosConectados) "Óculos conectados" else "Óculos IA")
            .setContentText(texto)
            .setOngoing(true)
            .setContentIntent(abrir)
            .addAction(Notification.Action.Builder(null, "Parar", parar).build())
            .build()
    }

    private fun mostrar(texto: String) {
        if (Registro.rodando) getSystemService(NotificationManager::class.java).notify(ID, notificacao(texto))
    }

    companion object {
        const val PARAR = "br.iot.oculos.PARAR"
        private const val CANAL = "oculos"
        private const val ID = 1
    }
}
