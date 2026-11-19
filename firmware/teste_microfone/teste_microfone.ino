// Teste do microfone INMP441 em tempo real.
// Abra Ferramentas > Plotter Serial (115200) e fale perto do microfone:
// a linha "esq" deve subir quando voce fala. "dir" fica perto de zero (L/R no GND).
// Ligacoes: SCK -> GPIO15, WS -> GPIO2, SD -> GPIO32, L/R -> GND (canal esquerdo).
#include <ESP_I2S.h>

const int MIC_SCK = 15, MIC_WS = 2, MIC_SD = 32;
I2SClass i2s;

void setup() {
  Serial.begin(115200);
  Serial.printf("PSRAM: %u bytes\n", ESP.getPsramSize());
  i2s.setPins(MIC_SCK, MIC_WS, -1, MIC_SD);
  if (!i2s.begin(I2S_MODE_STD, 16000, I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_STEREO)) {
    Serial.println("Erro ao iniciar I2S");
    while (true) delay(1000);
  }
}

void loop() {
  // ~64 ms de audio por linha (4 blocos de 256 quadros estereo)
  static int32_t bloco[512];
  double soma[2] = {0, 0}, soma2[2] = {0, 0};
  size_t total = 0;
  for (int b = 0; b < 4; b++) {
    size_t quadros = i2s.readBytes((char*)bloco, sizeof(bloco)) / 8;
    for (size_t q = 0; q < quadros; q++) {
      for (int c = 0; c < 2; c++) {
        double s = bloco[q * 2 + c] >> 14;  // mesma escala do firmware oculos_ptt
        soma[c] += s;
        soma2[c] += s * s;
      }
    }
    total += quadros;
  }
  if (total == 0) return;
  // nivel = desvio padrao (tira o deslocamento DC, sobra so o som)
  double nivel[2];
  for (int c = 0; c < 2; c++) {
    double media = soma[c] / total;
    double var = soma2[c] / total - media * media;
    nivel[c] = var > 0 ? sqrt(var) : 0;
  }
  Serial.printf("esq:%.0f,dir:%.0f\n", nivel[0], nivel[1]);
}
