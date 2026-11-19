package br.iot.oculos

import android.Manifest
import android.app.Activity
import android.content.Intent
import android.graphics.Typeface
import android.net.Uri
import android.os.Bundle
import android.os.PowerManager
import android.provider.Settings
import android.view.View
import android.view.WindowInsets
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import java.io.File
import java.net.Inet4Address
import java.net.NetworkInterface

class MainActivity : Activity() {
    private lateinit var status: TextView
    private lateinit var conexao: TextView
    private lateinit var enderecos: TextView
    private lateinit var botao: Button
    private lateinit var bateria: Button
    private lateinit var log: TextView
    private lateinit var rolagem: ScrollView
    private val atualizar: () -> Unit = { mostrar() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        Registro.arquivo = File(filesDir, "oculos.log")
        val dp = resources.displayMetrics.density
        fun px(v: Int) = (v * dp).toInt()

        val raiz = LinearLayout(this).apply { orientation = LinearLayout.VERTICAL }
        raiz.addView(TextView(this).apply {
            text = "Óculos IA"
            textSize = 26f
            setTypeface(typeface, Typeface.BOLD)
        })
        status = TextView(this).apply { textSize = 20f; setPadding(0, px(12), 0, px(4)) }
        conexao = TextView(this).apply { textSize = 15f }
        enderecos = TextView(this).apply { textSize = 13f; alpha = 0.7f; setPadding(0, px(4), 0, px(12)) }
        botao = Button(this).apply { setOnClickListener { alternar() } }
        bateria = Button(this).apply {
            text = "Liberar uso de bateria em segundo plano"
            setOnClickListener {
                startActivity(Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:$packageName")))
            }
        }
        log = TextView(this).apply { textSize = 11f; typeface = Typeface.MONOSPACE; setTextIsSelectable(true) }
        rolagem = ScrollView(this).apply { addView(log) }
        listOf(status, conexao, enderecos, botao, bateria).forEach { raiz.addView(it) }
        raiz.addView(rolagem, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f).apply {
            topMargin = px(12)
        })

        // targetSdk 35+: o conteúdo vai até as bordas; afasta das barras do sistema.
        val margem = px(20)
        raiz.setOnApplyWindowInsetsListener { v, insets ->
            val b = insets.getInsets(WindowInsets.Type.systemBars())
            v.setPadding(b.left + margem, b.top + margem, b.right + margem, b.bottom + margem)
            insets
        }
        setContentView(raiz)
        requestPermissions(arrayOf(Manifest.permission.POST_NOTIFICATIONS), 1)
        // Atalho para testes pelo cabo: adb shell am start -n br.iot.oculos/.MainActivity --ez iniciar true
        tratarAtalhos(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        tratarAtalhos(intent)
    }

    private fun tratarAtalhos(i: Intent) {
        if (i.getBooleanExtra("iniciar", false) && !Registro.rodando) iniciarServico()
        if (i.getBooleanExtra("parar", false) && Registro.rodando) {
            startService(Intent(this, OculosService::class.java).setAction(OculosService.PARAR))
        }
    }

    /** O Android só deixa iniciar o serviço com o app visível (não da tela de bloqueio). */
    private fun iniciarServico() {
        try {
            startForegroundService(Intent(this, OculosService::class.java))
        } catch (e: Exception) {
            Registro.log("não deu para iniciar agora (${e.javaClass.simpleName}): desbloqueie e toque em Iniciar")
        }
    }

    override fun onResume() {
        super.onResume()
        Registro.ouvir(atualizar)
        mostrar()
    }

    override fun onPause() {
        Registro.esquecer(atualizar)
        super.onPause()
    }

    private fun alternar() {
        if (Registro.rodando) {
            startService(Intent(this, OculosService::class.java).setAction(OculosService.PARAR))
        } else {
            iniciarServico()
        }
        botao.postDelayed({ mostrar() }, 300)
    }

    private fun mostrar() {
        status.text = Registro.status
        conexao.text = when {
            !Registro.rodando -> "Serviço parado"
            Registro.oculosConectados -> "● Óculos conectados"
            else -> "○ Óculos desconectados"
        }
        enderecos.text = "Os óculos conectam em: " + ips().joinToString("  ") { "$it:5001" }
        botao.text = if (Registro.rodando) "Parar" else "Iniciar"
        val pm = getSystemService(PowerManager::class.java)
        bateria.visibility = if (pm.isIgnoringBatteryOptimizations(packageName)) View.GONE else View.VISIBLE
        log.text = Registro.texto()
        rolagem.post { rolagem.fullScroll(View.FOCUS_DOWN) }
    }

    private fun ips(): List<String> = try {
        NetworkInterface.getNetworkInterfaces().toList()
            .filter { it.isUp && !it.isLoopback }
            .flatMap { i -> i.inetAddresses.toList().filterIsInstance<Inet4Address>().map { it.hostAddress ?: "" } }
            .filter { it.isNotEmpty() }
    } catch (_: Exception) {
        emptyList()
    }
}
