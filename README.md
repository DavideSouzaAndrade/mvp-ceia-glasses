# Óculos HUD de baixo custo

Projeto de Internet das Coisas: óculos com um ESP32 e um display OLED transparente. Você
diz "hey jarvis" e faz uma pergunta, e a resposta aparece na lente. A IA roda inteira no
celular, sem internet, até com a tela trancada e o celular no bolso.

```
ÓCULOS (ESP32-WROVER)                         CELULAR (app "Óculos IA", Galaxy S25+)
microfone INMP441 ─► áudio contínuo ─ Wi-Fi ─► wake word "hey jarvis" (openWakeWord)
DHT11 ─► temperatura e umidade ─────────────►  fim da fala (Silero VAD)
botão BOOT ─► push-to-talk ─────────────────►  fala → texto (Parakeet TDT 0.6B v3)
display OLED SSD1309 ◄─ resposta ◄──────────── resposta (Qwen 2.5 1.5B, llama.cpp)
```

## Pastas

| Pasta | O que tem |
|---|---|
| `firmware/` | Código do ESP32 (Arduino). |
| `app_android/` | O app do celular: um serviço em primeiro plano que roda todos os modelos. |
| `celular/` | O protótipo em Python que rodava no Termux. Tem o simulador dos óculos e os testes dos modelos. |
| `docs/` | Plano, resultados dos testes e roteiro do projeto. |
| `midia/` | Fotos e vídeos das demos. Fica fora do git. |

## App do celular

1. **Compilar o llama-server para Android** (só na primeira vez, precisa do NDK 29): `app_android/compilar_llama.sh`
2. **Gerar e instalar o APK:** `cd app_android && ./gradlew assembleDebug && adb install -r app/build/outputs/apk/debug/app-debug.apk`
3. **Modelos:** cerca de 1,8 GB, ficam fora do APK. `app_android/copiar_modelos.sh` copia os modelos do Termux para dentro do app.
4. **No celular:**
   1. Abra o app "Óculos IA" e toque em **Iniciar**.
   2. Libere o uso de bateria.
   3. Ligue o hotspot. Os óculos conectam na porta 5001.

**Teste sem os óculos:** rode `adb forward tcp:5001 tcp:5001` e depois `python3 celular/oculos_simulado.py`. O microfone do Mac faz o papel dos óculos.

## Firmware

| Sketch | O que faz |
|---|---|
| `oculos_stream` | Atual. Áudio contínuo para o app, com "hey jarvis", e o BOOT como push-to-talk. |
| `oculos_ptt` | Anterior. Grava enquanto o BOOT está apertado e manda para o `/ask` do Termux (`celular/ponte.py`). |
| `teste_microfone`, `teste_llm_tela` | Testes das peças. |

1. Copie `secrets.h.exemplo` para `secrets.h` e coloque o nome e a senha do hotspot do celular. O `secrets.h` não vai para o git.
2. Placa: ESP32-WROVER com PSRAM. O FQBN é `esp32:esp32:esp32:PSRAM=enabled`.
3. Bibliotecas: U8g2 e "DHT sensor library for ESPx".

**Pinos:**

| Peça | Pinos |
|---|---|
| Microfone INMP441 | SCK 15, WS 2, SD 32, L/R no GND |
| Display OLED SSD1309 (I2C) | SDA 13, SCL 14, RST 33 |
| DHT11 | GPIO 4 |

## Licenças dos modelos

Os modelos prontos do openWakeWord ("hey jarvis") são CC BY-NC-SA 4.0, ou seja, só para uso não
comercial. Por isso nenhum modelo vai para o repositório. Baixe os da escuta com
`celular/baixar_modelos.sh`. Para o Qwen e o Parakeet, veja `docs/resumo-llama-server-s25.md`.
