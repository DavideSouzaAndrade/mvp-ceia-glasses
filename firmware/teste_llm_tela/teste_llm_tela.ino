// Teste: ESP32 -> llama-server no celular -> resposta no OLED transparente.
// Nao usa o microfone. A pergunta vem do botao BOOT (perguntas prontas)
// ou do monitor serial (115200, digite a pergunta e aperte Enter).
//
// No celular: hotspot ligado (banda 2,4 GHz) e, no Termux, aberto na tela:
//   llama-server -m ~/models/qwen2.5-1.5b-instruct-q4_k_m.gguf --host 0.0.0.0 --port 8080 -c 2048 -t 5
#include <WiFi.h>
#include <HTTPClient.h>
#include <U8g2lib.h>
#include "secrets.h"  // WIFI_SSID e WIFI_SENHA

// ================= CONFIGURAR =================
const char* SERVIDOR = "";    // vazio = o proprio celular do hotspot (gateway)
const int   PORTA    = 8080;  // porta do llama-server
const int   MAX_TOKENS = 60;
const char* PROMPT_SISTEMA = "Responda em portugues do Brasil, em no maximo duas frases curtas.";
const char* PERGUNTAS[] = {
  "O que e um ESP32?",
  "Explique Internet das Coisas em uma frase.",
  "De uma dica rapida para apresentar um trabalho.",
};
// ==============================================

const int PINO_SDA = 13, PINO_SCL = 14, PINO_RST = 33;  // display (igual ao do grupo)
const int BOTAO = 0;                                     // BOOT

U8G2_SSD1309_128X64_NONAME0_F_HW_I2C tela(U8G2_R0, PINO_RST, PINO_SCL, PINO_SDA);

String linhas[40];
int nLinhas = 0, pagina = 0, proximaPergunta = 0;
unsigned long tPagina = 0;
String entradaSerial;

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

void mostrarTexto(const String& txt) {
  tela.setFont(u8g2_font_6x10_tf);
  nLinhas = quebrarLinhas(txt, linhas, 40);
  pagina = 0;
  tPagina = millis();
  mostrarPagina();
}

// ---------- Wi-Fi ----------
void listarRedes() {
  Serial.println("Redes visiveis (o ESP32 so enxerga 2,4 GHz):");
  int n = WiFi.scanNetworks();
  for (int i = 0; i < n; i++) {
    Serial.printf("  %s (%d dBm)\n", WiFi.SSID(i).c_str(), WiFi.RSSI(i));
  }
}

bool conectarWiFi() {
  if (WiFi.status() == WL_CONNECTED) return true;
  mensagem("Conectando...", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_SENHA);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) delay(200);
  if (WiFi.status() != WL_CONNECTED) {
    Serial.printf("Falha no Wi-Fi (status %d)\n", WiFi.status());
    listarRedes();
    return false;
  }
  Serial.print("Wi-Fi OK. IP: ");
  Serial.print(WiFi.localIP());
  Serial.print(" | gateway (celular): ");
  Serial.println(WiFi.gatewayIP());
  return true;
}

// ---------- JSON minimo ----------
String escaparJSON(const String& s) {
  String out;
  for (size_t i = 0; i < s.length(); i++) {
    char c = s[i];
    if (c == '"' || c == '\\') { out += '\\'; out += c; }
    else if (c == '\n') out += "\\n";
    else if (c == '\r') {}
    else out += c;
  }
  return out;
}

void anexarUTF8(String& out, uint32_t cp) {
  if (cp < 0x80) out += (char)cp;
  else if (cp < 0x800) { out += (char)(0xC0 | (cp >> 6)); out += (char)(0x80 | (cp & 0x3F)); }
  else { out += (char)(0xE0 | (cp >> 12)); out += (char)(0x80 | ((cp >> 6) & 0x3F)); out += (char)(0x80 | (cp & 0x3F)); }
}

// Pega choices[0].message.content da resposta do llama-server.
String extrairConteudo(const String& json) {
  int i = json.indexOf("\"content\"");
  if (i < 0) return "";
  i = json.indexOf(':', i) + 1;
  int tam = json.length();
  while (i < tam && json[i] == ' ') i++;
  if (i >= tam || json[i] != '"') return "";
  i++;
  String out;
  while (i < tam) {
    char c = json[i++];
    if (c == '"') break;
    if (c != '\\' || i >= tam) { out += c; continue; }
    char e = json[i++];
    if (e == 'n' || e == 't') out += ' ';
    else if (e == 'r') {}
    else if (e == 'u' && i + 4 <= tam) {
      uint32_t cp = strtoul(json.substring(i, i + 4).c_str(), nullptr, 16);
      i += 4;
      if (cp < 0xD800 || cp > 0xDFFF) anexarUTF8(out, cp);  // emojis ficam de fora
    } else out += e;  // \" \\ \/
  }
  out.trim();
  return out;
}

// ---------- pergunta ao LLM ----------
void perguntar(const String& pergunta) {
  Serial.printf("\nPERGUNTA: %s\n", pergunta.c_str());
  if (!conectarWiFi()) { mensagem("sem conexão", "Wi-Fi não encontrado"); return; }

  mensagem("Pensando...", pergunta.c_str());
  String host = strlen(SERVIDOR) ? String(SERVIDOR) : WiFi.gatewayIP().toString();
  String url = "http://" + host + ":" + String(PORTA) + "/v1/chat/completions";
  String corpo = String("{\"messages\":[{\"role\":\"system\",\"content\":\"") + escaparJSON(PROMPT_SISTEMA) +
                 "\"},{\"role\":\"user\",\"content\":\"" + escaparJSON(pergunta) +
                 "\"}],\"max_tokens\":" + String(MAX_TOKENS) + ",\"temperature\":0.3}";

  HTTPClient http;
  http.setConnectTimeout(3000);
  http.setTimeout(60000);
  unsigned long t0 = millis();
  if (!http.begin(url)) { mensagem("sem conexão", "URL inválida"); return; }
  http.addHeader("Content-Type", "application/json");
  int codigo = http.POST(corpo);
  String json = codigo > 0 ? http.getString() : "";
  http.end();
  unsigned long ms = millis() - t0;
  Serial.printf("POST %s -> %d em %lu ms\n", url.c_str(), codigo, ms);

  if (codigo != 200) {
    Serial.println(json);
    mensagem("sem conexão", codigo < 0 ? "celular não respondeu" : "erro no servidor");
    return;
  }
  String resposta = extrairConteudo(json);
  Serial.printf("RESPOSTA: %s\n", resposta.c_str());
  if (resposta.length() == 0) { Serial.println(json); mensagem("Resposta vazia", ""); return; }
  mostrarTexto(resposta);
}

void setup() {
  Serial.begin(115200);
  pinMode(BOTAO, INPUT_PULLUP);
  tela.setI2CAddress(0x3C * 2);
  tela.setBusClock(100000);
  tela.begin();

  if (conectarWiFi()) mensagem("Pronto!", "BOOT = perguntar");
  else mensagem("sem conexão", "Wi-Fi não encontrado");
  Serial.println("Digite uma pergunta e aperte Enter, ou aperte BOOT.");
}

void loop() {
  // pergunta pelo monitor serial
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      entradaSerial.trim();
      if (entradaSerial.length()) perguntar(entradaSerial);
      entradaSerial = "";
    } else {
      entradaSerial += c;
    }
  }

  // pergunta pronta pelo botao BOOT
  if (digitalRead(BOTAO) == LOW) {
    delay(30);
    if (digitalRead(BOTAO) == LOW) {
      int total = sizeof(PERGUNTAS) / sizeof(PERGUNTAS[0]);
      perguntar(PERGUNTAS[proximaPergunta]);
      proximaPergunta = (proximaPergunta + 1) % total;
      while (digitalRead(BOTAO) == LOW) delay(10);
    }
  }

  // troca de pagina a cada 3 s quando a resposta passa de 6 linhas
  if (nLinhas > 6 && millis() - tPagina > 3000) {
    int paginas = (nLinhas + 5) / 6;
    pagina = (pagina + 1) % paginas;
    tPagina = millis();
    mostrarPagina();
  }
}
