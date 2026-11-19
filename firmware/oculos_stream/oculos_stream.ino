// Óculos com escuta contínua: manda o áudio do microfone sem parar para o app do celular
// (porta 5001), que detecta "hey jarvis", percebe o fim da fala, transcreve e responde.
// O botão BOOT continua funcionando como push-to-talk.
//
// Protocolo (igual ao celular/oculos_simulado.py): 1 byte de tipo, 2 bytes de tamanho
// (big-endian) e o conteúdo.
//   óculos -> celular  A: áudio PCM16 mono 16 kHz (512 amostras)  B: botão "1"/"0"  S: "22.0;60"
//   celular -> óculos  E: "ouvindo" | "pensando" | "pronto"         R: texto da resposta
#include <WiFi.h>
#include <Wire.h>
#include <U8g2lib.h>
#include <ESP_I2S.h>
#include <DHTesp.h>   // biblioteca "DHT sensor library for ESPx"
#include "secrets.h"  // WIFI_SSID e WIFI_SENHA (copie de secrets.h.exemplo)

// ================= CONFIGURAR =================
const char* SERVIDOR = "";    // vazio = o próprio celular do hotspot (gateway). Para o Mac: IP dele.
const int   PORTA    = 5001;
const int   CANAL    = 0;     // 0 = esquerdo (L/R no GND), 1 = direito
// 16 = sem ganho, 15 = 2x, 14 = 4x. Com 14 a voz saturava (pico 100%).
const int   GANHO_SHIFT = 15;
// true = manda o nível do microfone para o Plotter Serial (115200); false = mensagens de texto.
const bool  MOSTRAR_NIVEL = false;
const int   PINO_DHT = 4;     // -1 = sem sensor. Não use o GPIO12 (a placa não liga).
// ==============================================

#define LOG(...) do { if (!MOSTRAR_NIVEL) Serial.printf(__VA_ARGS__); } while (0)

const int PINO_SDA = 13, PINO_SCL = 14, PINO_RST = 33;
const int MIC_SCK = 15, MIC_WS = 2, MIC_SD = 32;
const int BOTAO = 0;  // BOOT

const uint32_t TAXA = 16000;
const int AMOSTRAS = 512;  // 32 ms por mensagem

U8G2_SSD1309_128X64_NONAME0_F_HW_I2C tela(U8G2_R0, PINO_RST, PINO_SCL, PINO_SDA);
I2SClass i2s;
WiFiClient celular;
DHTesp dht;

struct Bloco { int16_t a[AMOSTRAS]; };
QueueHandle_t fila;              // blocos de áudio da tarefa de captura para o loop
volatile float nivelAtual = 0;   // volume do último bloco (escala de 16 bits)

enum Estado { DESCONECTADO, ESPERANDO, OUVINDO, PENSANDO, RESPOSTA };
Estado estado = DESCONECTADO;

String linhas[30];
int nLinhas = 0, pagina = 0;
unsigned long tPagina = 0, tResposta = 0, tConexao = 0, tDHT = 0, tDHTok = 0, tSensor = 0, tNivel = 0;
float temperatura = NAN, umidade = NAN;
bool botaoApertado = false;

// ---------- tela ----------
void mensagem(const char* l1, const char* l2 = "") {
  nLinhas = 0;
  tela.clearBuffer();
  tela.setFont(u8g2_font_7x14B_tf);
  tela.drawUTF8(0, 28, l1);
  tela.setFont(u8g2_font_6x10_tf);
  tela.drawUTF8(0, 48, l2);
  tela.sendBuffer();
}

// Barra de volume na última linha (atualiza só essa faixa, é rápido).
void barraNivel(float nivel) {
  float db = 20.0f * log10f(fmaxf(nivel, 1.0f) / 32768.0f);
  int largura = constrain((int)((db + 60.0f) * 128.0f / 60.0f), 0, 128);
  tela.setDrawColor(0);
  tela.drawBox(0, 56, 128, 8);
  tela.setDrawColor(1);
  tela.drawFrame(0, 57, 128, 7);
  tela.drawBox(0, 57, largura, 7);
  tela.updateDisplayArea(0, 7, 16, 1);
}

int quebrarLinhas(const String& txt, String saida[], int maxLinhas) {
  int n = 0, i = 0, tam = txt.length();
  String atual;
  while (i < tam && n < maxLinhas) {
    int fim = txt.indexOf(' ', i);
    if (fim < 0) fim = tam;
    String palavra = txt.substring(i, fim);
    i = fim + 1;
    if (palavra.length() == 0) continue;
    String teste = atual;
    if (teste.length()) teste += " ";
    teste += palavra;
    if (tela.getUTF8Width(teste.c_str()) <= 128) {
      atual = teste;
    } else {
      if (atual.length()) saida[n++] = atual;
      atual = palavra;
    }
  }
  if (atual.length() && n < maxLinhas) saida[n++] = atual;
  return n;
}

void mostrarPagina() {
  tela.clearBuffer();
  tela.setFont(u8g2_font_6x10_tf);
  for (int i = 0; i < 6; i++) {
    int k = pagina * 6 + i;
    if (k >= nLinhas) break;
    tela.drawUTF8(0, 10 + i * 10, linhas[k].c_str());
  }
  tela.sendBuffer();
}

void mostrarTexto(String txt) {
  txt.replace("\n", " ");
  tela.setFont(u8g2_font_6x10_tf);
  nLinhas = quebrarLinhas(txt, linhas, 30);
  pagina = 0;
  tPagina = millis();
  mostrarPagina();
}

void telaEsperando() {
  estado = ESPERANDO;
  mensagem("Diga \"hey jarvis\"", "ou segure BOOT");
}

// ---------- captura de áudio (tarefa própria, para a tela e o Wi-Fi não cortarem o som) ----------
void tarefaAudio(void*) {
  static int32_t bruto[512];  // 256 quadros estéreo de 32 bits
  Bloco b;
  int n = 0;
  float xAnt = 0, yAnt = 0;
  bool primeira = true;
  double soma2 = 0;
  for (;;) {
    size_t quadros = i2s.readBytes((char*)bruto, sizeof(bruto)) / 8;
    for (size_t q = 0; q < quadros; q++) {
      float x = (float)(bruto[q * 2 + CANAL] >> GANHO_SHIFT);
      if (primeira) { xAnt = x; primeira = false; }
      float y = x - xAnt + 0.995f * yAnt;  // passa-alta: tira o deslocamento DC do microfone
      xAnt = x;
      yAnt = y;
      int32_t s = (int32_t)y;
      if (s > 32767) s = 32767;
      if (s < -32768) s = -32768;
      b.a[n++] = (int16_t)s;
      soma2 += y * y;
      if (n == AMOSTRAS) {
        nivelAtual = sqrtf(soma2 / AMOSTRAS);
        xQueueSend(fila, &b, 0);  // fila cheia (sem conexão): descarta
        n = 0;
        soma2 = 0;
      }
    }
  }
}

// ---------- conexão com o celular ----------
void enviarMsg(char tipo, const uint8_t* dados, uint16_t tam) {
  if (!celular.connected()) return;
  static uint8_t buf[3 + AMOSTRAS * 2];
  if (tam > sizeof(buf) - 3) tam = sizeof(buf) - 3;
  buf[0] = tipo;
  buf[1] = tam >> 8;
  buf[2] = tam & 0xFF;
  memcpy(buf + 3, dados, tam);
  celular.write(buf, 3 + tam);
}

void enviarTexto(char tipo, const String& s) {
  enviarMsg(tipo, (const uint8_t*)s.c_str(), s.length());
}

void conectar() {
  if (celular.connected() || millis() - tConexao < 2000) return;
  tConexao = millis();
  if (WiFi.status() != WL_CONNECTED) {
    mensagem("Conectando...", WIFI_SSID);
    WiFi.begin(WIFI_SSID, WIFI_SENHA);
    unsigned long t0 = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - t0 < 10000) delay(200);
    if (WiFi.status() != WL_CONNECTED) {
      mensagem("sem Wi-Fi", WIFI_SSID);
      return;
    }
    WiFi.setSleep(false);  // sem economia de energia: o áudio não atrasa
    LOG("Wi-Fi OK. IP %s, gateway %s\n", WiFi.localIP().toString().c_str(),
        WiFi.gatewayIP().toString().c_str());
  }
  String host = strlen(SERVIDOR) ? String(SERVIDOR) : WiFi.gatewayIP().toString();
  if (estado != DESCONECTADO) mensagem("Procurando o", "celular...");
  estado = DESCONECTADO;
  if (celular.connect(host.c_str(), PORTA, 3000)) {
    celular.setNoDelay(true);
    LOG("Conectado ao celular %s:%d\n", host.c_str(), PORTA);
    xQueueReset(fila);
    telaEsperando();
  } else {
    mensagem("Procurando o", ("celular " + host).c_str());
  }
}

// Lê as mensagens do celular (estado e resposta).
void receber() {
  static uint8_t cab[3];
  static int nCab = 0;
  static String texto;
  static int faltam = -1;
  static char tipo = 0;
  while (celular.available()) {
    int c = celular.read();
    if (c < 0) break;
    if (faltam < 0) {
      cab[nCab++] = c;
      if (nCab == 3) {
        tipo = cab[0];
        faltam = (cab[1] << 8) | cab[2];
        nCab = 0;
        texto = "";
      }
    } else {
      texto += (char)c;
      faltam--;
    }
    if (faltam == 0) {
      faltam = -1;
      if (tipo == 'R') {
        LOG("Resposta: %s\n", texto.c_str());
        estado = RESPOSTA;
        tResposta = millis();
        mostrarTexto(texto);
      } else if (tipo == 'E') {
        if (texto == "ouvindo") {
          estado = OUVINDO;
          mensagem("Ouvindo...", "");
        } else if (texto == "pensando") {
          estado = PENSANDO;
          mensagem("Pensando...", "");
        } else if (texto == "pronto" && estado != RESPOSTA) {
          telaEsperando();
        }
      }
    }
  }
}

// ---------- DHT11 ----------
void lerDHT() {
  tDHT = millis();
  TempAndHumidity v = dht.getTempAndHumidity();
  if (dht.getStatus() == DHTesp::ERROR_NONE) {
    temperatura = v.temperature;
    umidade = v.humidity;
    tDHTok = millis();
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(BOTAO, INPUT_PULLUP);

  tela.setI2CAddress(0x3C * 2);
  tela.setBusClock(100000);
  tela.begin();

  if (PINO_DHT >= 0) dht.setup(PINO_DHT, DHTesp::DHT11);

  i2s.setPins(MIC_SCK, MIC_WS, -1, MIC_SD);
  if (!i2s.begin(I2S_MODE_STD, TAXA, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO)) {
    mensagem("Erro no I2S", "confira o microfone");
    while (true) delay(1000);
  }
  fila = xQueueCreate(16, sizeof(Bloco));  // ~0,5 s de folga
  // Núcleo 1, prioridade acima do loop: a captura nunca espera a tela ou o Wi-Fi.
  xTaskCreatePinnedToCore(tarefaAudio, "audio", 8192, nullptr, 3, nullptr, 1);

  WiFi.mode(WIFI_STA);
  mensagem("Conectando...", WIFI_SSID);
}

void loop() {
  conectar();

  // Áudio: tudo o que a tarefa capturou vai para o celular.
  Bloco b;
  while (xQueueReceive(fila, &b, 0) == pdTRUE) {
    if (celular.connected()) enviarMsg('A', (const uint8_t*)b.a, sizeof(b.a));
  }

  if (celular.connected()) receber();

  // Botão BOOT: push-to-talk pelo mesmo protocolo.
  bool apertado = digitalRead(BOTAO) == LOW;
  if (apertado != botaoApertado) {
    delay(20);  // debounce
    if ((digitalRead(BOTAO) == LOW) == apertado) {
      botaoApertado = apertado;
      enviarTexto('B', apertado ? "1" : "0");
      LOG("Botão %s\n", apertado ? "apertado" : "solto");
    }
  }

  // DHT11 a cada 3 s; a leitura vai para o celular junto.
  if (PINO_DHT >= 0 && millis() - tDHT > 3000) {
    lerDHT();
    if (!isnan(temperatura) && millis() - tDHTok < 30000) {
      enviarTexto('S', String(temperatura, 1) + ";" + String(umidade, 0));
    }
  }

  // Nível do microfone: barra na tela enquanto ouve; Plotter Serial se ativado.
  if (millis() - tNivel > 100) {
    tNivel = millis();
    if (estado == OUVINDO) barraNivel(nivelAtual);
    if (MOSTRAR_NIVEL) Serial.printf("nivel:%.0f\n", nivelAtual);
  }

  // Resposta longa: troca de página a cada 3 s. Depois de 20 s volta para a tela de espera.
  if (estado == RESPOSTA) {
    if (nLinhas > 6 && millis() - tPagina > 3000) {
      pagina = (pagina + 1) % ((nLinhas + 5) / 6);
      tPagina = millis();
      mostrarPagina();
    }
    if (millis() - tResposta > 20000) telaEsperando();
  }

  delay(2);
}
