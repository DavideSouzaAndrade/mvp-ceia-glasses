#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <U8g2lib.h>
#include <ESP_I2S.h>
#include <DHTesp.h>   // biblioteca "DHT sensor library for ESPx"
#include "secrets.h"

// ================= CONFIGURAR =================
// WIFI_SSID e WIFI_SENHA ficam em secrets.h (nao compartilhe esse arquivo)
const char* SERVIDOR   = "";   // vazio = o próprio celular do hotspot. Para testar no Mac: IP do Mac, ex. "172.20.10.3"
const int   PORTA      = 5000;
const int   CANAL      = 0;    // 0 = esquerdo, 1 = direito (pelo teste do microfone)
// true  = manda so o nivel do microfone pela serial (abra o Plotter Serial a 115200)
// false = manda as mensagens de texto (Wi-Fi, POST, resposta) para o Monitor Serial
const bool  MOSTRAR_NIVEL = true;
// GPIO do pino de dados (DATA/OUT) do DHT11. -1 = sem sensor.
// Nao use o GPIO12: com o pull-up do DHT nele a placa nao liga.
const int   PINO_DHT   = 4;
// ==============================================

#define LOG(...) do { if (!MOSTRAR_NIVEL) Serial.printf(__VA_ARGS__); } while (0)

const int PINO_SDA = 13, PINO_SCL = 14, PINO_RST = 33;
const int MIC_SCK = 15, MIC_WS = 2, MIC_SD = 32;
const int BOTAO = 0;  // BOOT

const uint32_t TAXA = 16000;
const uint32_t MAX_AMOSTRAS = TAXA * 5;  // 5 s
const int GANHO_SHIFT = 14;              // 16 = sem ganho, 14 = 4x

U8G2_SSD1309_128X64_NONAME0_F_HW_I2C tela(U8G2_R0, PINO_RST, PINO_SCL, PINO_SDA);
I2SClass i2s;
uint8_t* wav = nullptr;  // 44 bytes de cabeçalho + PCM

String linhas[30];
int nLinhas = 0, pagina = 0;
unsigned long tPagina = 0;
int picoGravacao = 0;  // maior amostra da ultima gravacao (0 a 32767)

DHTesp dht;
float temperatura = NAN, umidade = NAN;
unsigned long tDHT = 0, tDHTok = 0;

// Le o DHT11 (leva ~25 ms). Guarda a ultima leitura boa.
void lerDHT() {
  tDHT = millis();
  TempAndHumidity v = dht.getTempAndHumidity();
  if (dht.getStatus() == DHTesp::ERROR_NONE) {
    temperatura = v.temperature;
    umidade = v.humidity;
    tDHTok = millis();
  } else {
    LOG("DHT: %s\n", dht.getStatusString());
  }
}

bool leituraDHTvalida() {
  return PINO_DHT >= 0 && !isnan(temperatura) && millis() - tDHTok < 30000;
}

// Nivel do som (desvio padrao, na escala de 16 bits) para o Plotter Serial.
void plotarNivel(float nivel) {
  if (MOSTRAR_NIVEL) Serial.printf("nivel:%.0f\n", nivel);
}

// Barra de volume na ultima linha da tela (atualiza so essa faixa, e rapido).
void barraNivel(float nivel) {
  float db = 20.0f * log10f(fmaxf(nivel, 1.0f) / 32768.0f);  // -90 a 0 dB
  int largura = constrain((int)((db + 60.0f) * 128.0f / 60.0f), 0, 128);
  tela.setDrawColor(0);
  tela.drawBox(0, 56, 128, 8);
  tela.setDrawColor(1);
  tela.drawFrame(0, 57, 128, 7);
  tela.drawBox(0, 57, largura, 7);
  tela.updateDisplayArea(0, 7, 16, 1);
}

void mensagem(const char* l1, const char* l2 = "") {
  nLinhas = 0;
  tela.clearBuffer();
  tela.setFont(u8g2_font_7x14B_tf);
  tela.drawUTF8(0, 28, l1);
  tela.setFont(u8g2_font_6x10_tf);
  tela.drawUTF8(0, 48, l2);
  tela.sendBuffer();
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

void conectarWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  mensagem("Conectando...", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_SENHA);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 10000) delay(200);
  if (WiFi.status() == WL_CONNECTED) {
    LOG("Wi-Fi OK. IP: %s | gateway: %s\n", WiFi.localIP().toString().c_str(),
        WiFi.gatewayIP().toString().c_str());
  }
}

void cabecalhoWAV(uint8_t* h, uint32_t bytesDados) {
  memcpy(h, "RIFF", 4);
  *(uint32_t*)(h + 4) = 36 + bytesDados;
  memcpy(h + 8, "WAVEfmt ", 8);
  *(uint32_t*)(h + 16) = 16;        // tamanho do bloco fmt
  *(uint16_t*)(h + 20) = 1;         // PCM
  *(uint16_t*)(h + 22) = 1;         // mono
  *(uint32_t*)(h + 24) = TAXA;
  *(uint32_t*)(h + 28) = TAXA * 2;  // bytes por segundo
  *(uint16_t*)(h + 32) = 2;         // bytes por amostra
  *(uint16_t*)(h + 34) = 16;        // bits
  memcpy(h + 36, "data", 4);
  *(uint32_t*)(h + 40) = bytesDados;
}

size_t gravar() {
  int16_t* pcm = (int16_t*)(wav + 44);
  static int32_t bloco[512];  // 256 quadros estéreo de 32 bits
  for (int i = 0; i < 4; i++) i2s.readBytes((char*)bloco, sizeof(bloco));  // descarta áudio antigo
  size_t n = 0;
  float xAnt = 0, yAnt = 0;  // filtro passa-alta: tira o deslocamento DC do microfone
  bool primeira = true;
  double soma2 = 0;
  size_t contagem = 0, blocos = 0;
  picoGravacao = 0;
  while (digitalRead(BOTAO) == LOW && n < MAX_AMOSTRAS) {
    size_t quadros = i2s.readBytes((char*)bloco, sizeof(bloco)) / 8;
    for (size_t q = 0; q < quadros && n < MAX_AMOSTRAS; q++) {
      float x = (float)(bloco[q * 2 + CANAL] >> GANHO_SHIFT);
      if (primeira) { xAnt = x; primeira = false; }
      float y = x - xAnt + 0.995f * yAnt;
      xAnt = x;
      yAnt = y;
      int32_t s = (int32_t)y;
      if (s > 32767) s = 32767;
      if (s < -32768) s = -32768;
      if (abs(s) > picoGravacao) picoGravacao = abs(s);
      pcm[n++] = (int16_t)s;
      soma2 += y * y;
      contagem++;
    }
    if (++blocos % 4 == 0 && contagem) {  // ~64 ms
      float nivel = sqrtf(soma2 / contagem);
      plotarNivel(nivel);
      barraNivel(nivel);
      soma2 = 0;
      contagem = 0;
    }
  }
  return n;
}

bool enviar(size_t amostras, String& resposta) {
  conectarWiFi();
  if (WiFi.status() != WL_CONNECTED) return false;
  String host = strlen(SERVIDOR) ? String(SERVIDOR) : WiFi.gatewayIP().toString();
  String url = "http://" + host + ":" + String(PORTA) + "/ask";
  uint32_t bytes = amostras * 2;
  cabecalhoWAV(wav, bytes);

  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(60000);
  if (!http.begin(url)) return false;
  http.addHeader("Content-Type", "audio/wav");
  if (leituraDHTvalida()) {  // a ponte usa isso quando a pergunta e sobre temperatura
    http.addHeader("X-Temperatura", String(temperatura, 1));
    http.addHeader("X-Umidade", String(umidade, 0));
  }
  int codigo = http.POST(wav, 44 + bytes);
  if (codigo == 200) resposta = http.getString();
  LOG("POST %s -> %d\n", url.c_str(), codigo);
  http.end();
  return codigo == 200;
}

void setup() {
  Serial.begin(115200);
  pinMode(BOTAO, INPUT_PULLUP);

  tela.setI2CAddress(0x3C * 2);
  tela.setBusClock(100000);
  tela.begin();

  wav = (uint8_t*)ps_malloc(44 + MAX_AMOSTRAS * 2);
  if (!wav) wav = (uint8_t*)malloc(44 + MAX_AMOSTRAS * 2);
  if (!wav) {
    mensagem("Sem memoria", "ative a PSRAM");
    while (true) delay(1000);
  }

  if (PINO_DHT >= 0) dht.setup(PINO_DHT, DHTesp::DHT11);

  i2s.setPins(MIC_SCK, MIC_WS, -1, MIC_SD);
  if (!i2s.begin(I2S_MODE_STD, TAXA, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO)) {
    mensagem("Erro no I2S", "confira o microfone");
    while (true) delay(1000);
  }

  conectarWiFi();
  if (WiFi.status() == WL_CONNECTED) mensagem("Pronto!", "Segure BOOT e fale");
  else mensagem("sem conexão", "Wi-Fi não encontrado");
}

void loop() {
  if (digitalRead(BOTAO) == LOW) {
    mensagem("Gravando...", "solte para enviar");
    size_t n = gravar();
    int picoPct = picoGravacao * 100 / 32767;
    LOG("Gravou %u amostras (%.1f s), pico %d%%\n", (unsigned)n, n / (float)TAXA, picoPct);
    if (n < TAXA * 3 / 10) {
      mensagem("Muito curto", "segure BOOT e fale");
    } else {
      char info[32];
      snprintf(info, sizeof(info), "%.1f s | pico %d%%", n / (float)TAXA, picoPct);
      mensagem("Pensando...", info);  // pico perto de 0% = microfone sem som
      String resposta;
      unsigned long t0 = millis();
      if (enviar(n, resposta)) {
        LOG("Resposta em %lu ms: %s\n", millis() - t0, resposta.c_str());
        mostrarTexto(resposta);
      } else {
        mensagem("sem conexão", "puck inalcançável");
      }
    }
    while (digitalRead(BOTAO) == LOW) delay(10);  // espera soltar
  }

  // DHT11 a cada 3 s (ele precisa de pelo menos 1 s entre leituras).
  if (PINO_DHT >= 0 && millis() - tDHT > 3000) lerDHT();

  // Parado: le ~64 ms de audio e manda o nivel para o Plotter Serial.
  if (MOSTRAR_NIVEL) {
    static int32_t bloco[512];
    double soma = 0, soma2 = 0;
    size_t total = 0;
    for (int b = 0; b < 4 && digitalRead(BOTAO) == HIGH; b++) {
      size_t quadros = i2s.readBytes((char*)bloco, sizeof(bloco)) / 8;
      for (size_t q = 0; q < quadros; q++) {
        double s = bloco[q * 2 + CANAL] >> GANHO_SHIFT;
        soma += s;
        soma2 += s * s;
      }
      total += quadros;
    }
    if (total) {
      double media = soma / total, var = soma2 / total - media * media;
      plotarNivel(var > 0 ? sqrt(var) : 0);
    }
  }

  if (nLinhas > 6 && millis() - tPagina > 3000) {
    int paginas = (nLinhas + 5) / 6;
    pagina = (pagina + 1) % paginas;
    tPagina = millis();
    mostrarPagina();
  }
}
