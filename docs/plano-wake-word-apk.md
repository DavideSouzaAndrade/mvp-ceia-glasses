# Plano: wake word "hey jarvis" e app único no celular

Data: 19/11/2026. Ainda não foi testado: o celular não estava conectado quando o plano foi escrito.

## Decisões

- Wake word: **"hey jarvis"**, modelo pronto do openWakeWord (`hey_jarvis_v0.1`). Só treinamos um modelo próprio se ele errar muito com o nosso sotaque.
- O áudio vem do **microfone dos óculos**. Com o celular no bolso, o microfone dele fica abafado. O ESP32 não aguenta rodar o openWakeWord, então ele passa a mandar áudio contínuo para o celular, e a detecção roda lá.
- O **botão BOOT continua funcionando** como push-to-talk, como plano B.
- Primeiro fazemos um protótipo no Termux (fases 0 e 1). Depois empacotamos tudo num APK (fase 2). O protocolo entre os óculos e o celular é o mesmo nas duas fases, então o firmware não muda quando o APK chegar.

## Como vai funcionar

```
ÓCULOS (ESP32)                                CELULAR
INMP441 ─► int16, 16 kHz ─► TCP :5001 ─────►  openWakeWord ("hey jarvis")
BOOT    ─► BOTAO aperta/solta ─────────────►      │ detectou
DHT11   ─► SENSOR temp/umid (a cada 3 s) ──►      ▼
                                              grava o comando até 0,8 s de silêncio
                                              (Silero VAD) ou no máximo 8 s
                                                  ▼
OLED    ◄─ ESTADO ouvindo/pensando/pronto ◄─  Parakeet ─► Qwen 2.5 1.5B (+ DHT)
OLED    ◄─ RESPOSTA texto ◄─────────────────────────────────┘
```

- **Banda:** o áudio usa 32 KB/s (cerca de 256 kbit/s), pouco para o hotspot.
- **Frase de uma vez só** ("Hey jarvis, qual a capital da França?"):
  - O celular guarda os últimos 2 s de áudio. O comando começa logo depois da detecção, com uns 0,3 s de folga.
  - O "hey jarvis" que sobrar no começo é tirado da transcrição antes de chamar o modelo.
- **Mensagens:** cada uma leva 1 byte de tipo, 2 bytes de tamanho e o conteúdo.

  | Tipo | Sentido | Conteúdo |
  |---|---|---|
  | `A` | óculos → celular | Bloco de áudio PCM16 (512 amostras = 32 ms) |
  | `B` | óculos → celular | Botão apertado (1) ou solto (0) |
  | `S` | óculos → celular | `22.0;60` (temperatura e umidade) |
  | `E` | celular → óculos | `ouvindo`, `pensando` ou `pronto` |
  | `R` | celular → óculos | Texto da resposta |

## Resultados no Mac (19/11), sem os óculos

Código: `celular/escuta.py` (wake word, VAD e máquina de estados) e `celular/testar_modelos.py`.

- **Inglês:** as vozes sintéticas dizendo "Hey Jarvis" deram nota entre 0,92 e 0,999 (5 de 5), com detecção uns 60 ms depois do fim da palavra.
- **Disparo falso:** nenhum em 4 min de conversa em português dos vídeos da demo. A nota máxima foi 0,13.
- **Sotaque:** as vozes pt-BR com o J do português ("Jarvis" com som de "já") não acordam (0 de 6). Com a grafia "Djárvis" acordam em 2 de 4 vozes, e com "Rêi Djárvis" em 2 de 4. Isso precisa de teste com voz de verdade.
- **Fluxo completo:**
  - O comando direto ("Hey Jarvis, qual é a capital da França?"), o comando com pausa depois da wake word e o comando com conversa antes saíram com a transcrição certa.
  - "Hey Jarvis" sem pergunta depois volta a esperar depois de 4 s.
- **CPU no Mac:** a wake word gasta 14 ms por segundo de áudio, e o VAD 2,5 ms.

## Resultados no S25+ (19/11)

- **Testes isolados:** a wake word e o VAD deram exatamente as mesmas notas do Mac. A wake word gasta 15 ms de CPU por segundo de áudio e o VAD 3 ms.
- **Fluxo completo:** com o Parakeet e o Qwen já aquecidos, do fim do silêncio até a resposta leva cerca de 0,4 s (Parakeet 130–180 ms, LLM 210–290 ms com a pergunta repetida). A primeira chamada leva cerca de 2,7 s.
- **O Android bloqueia a rede, até o 127.0.0.1, do app que não está aberto.** Com o Termux fechado, o llama-server iniciado por `run-as` não recebia nenhuma conexão. Bastou abrir o Termux para funcionar. Isso confirma que o APK precisa do serviço em primeiro plano.
- **`celular/ponte_stream.py` + `celular/oculos_simulado.py`:** o Mac faz o papel dos óculos, com o mesmo protocolo. O teste com WAV funcionou, incluindo uma pergunta sobre o sensor ("Sim, está quente. A temperatura é de 29,3°C.").

- **Primeiro teste com voz de verdade** (microfone do MacBook → cabo → S25+):
  - "Hey Jarvis" acordou com nota 0,91, e "Ei, Jarvis" com 0,57, muito perto do limiar de 0,5.
  - O Parakeet transcreveu certo, e a wake word saiu da pergunta.
  - Tempos: STT 230–520 ms, LLM 0,9–1,4 s.
  - Ainda não sabemos a taxa de acerto: o log não mostra as tentativas que falharam.

## Resultados do app Android (19/11)

O app `app_android/` substitui o Termux. Ele tem:
- um serviço em primeiro plano do tipo `connectedDevice`, com wake lock;
- a wake word, o VAD e o Parakeet em Kotlin com onnxruntime-android;
- o llama-server compilado com o NDK e levado no APK como `libllama_server.so`.

**Funcionamento:**
- O app sobe em cerca de 4 s.
- Os testes com áudio gravado deram os mesmos resultados do Python.
- Com a tela acesa: STT de 150 a 180 ms e LLM de 0,2 a 0,7 s.

**Causa da lentidão com a tela apagada:**
- Com a tela apagada, a Samsung põe o app no cpuset `moderate`, com 4 núcleos (0-1 e 4-5).
- Com `-t 5`, as threads do llama.cpp ficam esperando umas pelas outras, e o LLM levou 30 s.

**Comparação de threads, com a tela apagada (4 perguntas cada):**

| Threads | STT (ms) | LLM (ms) | Média de STT + LLM |
|---|---|---|---|
| `-t 4` | 448, 353, 1341, 387 | 1220, 1937, 498, 450 | 1,66 s |
| `-t 3` | 425, 396, 409, 402 | 1607, 2589, 825, 484 | 1,78 s |

Ficou `-t 4` como padrão. Para testar outro valor, grave um arquivo `files/llama_args.txt` no app.

**Cuidados:**
- O Android não deixa iniciar o serviço com a tela bloqueada. O atalho `am start ... --ez iniciar true` só funciona com o celular desbloqueado.
- O app precisa estar liberado na bateria, para o wake lock valer no modo Doze.

**Prompt do sensor (19/11):**
- O prompt antigo errava 6 de 10 perguntas de sim ou não. Ele dizia "Sim, está quente" a 12, 18 e 24 °C, e "fria" a 29,3 °C.
- O novo dá ao Qwen respostas prontas: "Não, não está calor, 18,0 °C." e "Sim, está calor, 31,5 °C.".
- Com o prompt novo, as perguntas de quente, frio, temperatura e clima acertaram todas, de 12 a 35 °C.
- Limitação: "Tá abafado?" sempre recebe "não".

**Firmware `firmware/oculos_stream` (19/11):**
- Compila, usando 74% da flash. Ainda não foi testado na placa.
- O áudio é capturado numa tarefa no núcleo 1, com fila de 0,5 s, e enviado como mensagens `A` de 32 ms.
- A tela mostra os estados `E` e a resposta `R`. O BOOT manda `B`, e o DHT manda `S` a cada 3 s.
- O ganho caiu para `>>15` (2x), porque com `>>14` a voz saturava.

## Fase 0: tela apagada no Termux (15 min)

O `termux-wake-lock` nunca foi ligado (seção 8 do `resumo-llama-server-s25.md`). A suspeita é que o celular dorme no meio da resposta quando a tela apaga.

1. Rodar `termux-wake-lock` e confirmar que a notificação do Termux mostra o wake lock ativo.
2. Liberar o Termux na bateria: Configurações → Bateria → Limites de uso em segundo plano → Apps que nunca suspendem. No app, deixar a bateria em "Sem restrições".
3. Medir `/ask` com a tela acesa e com a tela apagada (cabeçalhos `X-STT-ms` e `X-LLM-ms`).

Se o tempo com a tela apagada ficar igual, confirmamos a causa: o APK precisa de wake lock e de um serviço em primeiro plano.

## Fase 1: wake word no Termux (protótipo)

**Celular:**
- Baixar os modelos no Mac e mandar por adb:
  - `melspectrogram.onnx`, `embedding_model.onnx` e `hey_jarvis_v0.1.onnx`, das releases do openWakeWord.
  - `silero_vad.onnx`.
- Novo `celular/ponte_stream.py`, um servidor TCP na porta 5001:
  - O pipeline do openWakeWord é escrito com numpy e onnxruntime, que já estão no Termux. O `pip install openwakeword` puxaria scipy e scikit-learn, pesados de instalar lá.
  - O pipeline: blocos de 80 ms → melspectrograma → embedding → modelo `hey_jarvis` → pontuação. Começamos com o limiar em 0,5.
  - Reaproveita do `ponte.py` o STT, o LLM, o `contexto_sensor` e o prompt.
  - A ponte atual (`/ask` na porta 5000) continua igual.

**Óculos:**
- Novo firmware `firmware/oculos_stream`, uma cópia do `oculos_ptt`:
  - Uma tarefa de áudio num núcleo: I2S, filtro DC, int16 e um buffer circular.
  - Uma tarefa de rede no outro núcleo: socket TCP com reconexão automática e `WiFi.setSleep(false)` para baixa latência.
  - Telas: "Diga hey jarvis", "Ouvindo..." com a barra de nível, "Pensando..." e a resposta.
  - O BOOT vira mensagem `B` no mesmo socket, e o DHT vira mensagem `S`.

**Testes:**

| Teste | Como |
|---|---|
| Acerto | 20 tentativas por pessoa. Meta: pelo menos 18 detecções. |
| Falso disparo | 30 min de conversa ou vídeo sem falar "jarvis". Meta: no máximo 1. |
| Latência | Do fim da fala até o texto na lente. Comparar com o push-to-talk. |

Ajustamos o limiar e, se precisar, exigimos dois quadros seguidos acima dele.

**Pré-requisito:** o microfone voltar a funcionar. Na última leitura, ele dava `FFFFFFFF` em todas as palavras, e isso é problema de fiação.

## Fase 2: app único (APK)

**Ferramentas no Mac:**
- Já instalados: Android Studio, SDK (plataformas 33–36.1), JDK 17 e adb.
- Falta o NDK: instalar pelo SDK Manager.

**Serviço:**
- Feito em Kotlin. A versão de debug é instalada por adb.
- Serviço em primeiro plano do tipo `connectedDevice`, porque os óculos são um aparelho ligado pela rede.
- Notificação fixa mostrando o estado.
- Wake lock parcial (`PARTIAL_WAKE_LOCK`), para a CPU não dormir com a tela apagada.
- Bloqueio de Wi-Fi em baixa latência (`WifiLock`), para não atrasar os pacotes.
- Pedido para ignorar a otimização de bateria e entrar em "Apps que nunca suspendem".

**Peças dentro do app:**

| Peça | Como |
|---|---|
| Servidor dos óculos | TCP na porta 5001, com o mesmo protocolo da fase 1 |
| Wake word e VAD | onnxruntime-android com os mesmos `.onnx` |
| STT | Parakeet no onnxruntime-android. Portar o decodificador do onnx-asr (`nemo128` → `encoder` → `decoder_joint`). Testar se o texto sai igual ao do Python com o mesmo WAV. |
| LLM | llama.cpp compilado com o NDK e chamado por JNI, dentro do próprio processo. Mesmo Qwen 2.5 1.5B Q4_K_M. |
| Sensor | `contexto_sensor` portado |

**Modelos:** são cerca de 1,8 GB, ficam fora do APK e são copiados por adb para a pasta do app (`run-as`, como fazemos no Termux).

**Tela do app:** iniciar e parar, estado, última pergunta e resposta, e os tempos de cada etapa.

**Velocidade:** comparar os tok/s com o Termux, que faz 36 tok/s com `-t 5`. Se ficar abaixo, ajustar as flags de compilação para o Snapdragon 8 Elite.

## Fase 3: no bolso

- Usar por 30 min com a tela trancada e o celular no bolso.
- Medir:
  - a latência;
  - a bateria do celular (% por hora);
  - a temperatura;
  - se o serviço sobrevive.

## Riscos

| Risco | O que fazer |
|---|---|
| Sotaque: o `hey_jarvis` foi treinado com vozes em inglês, e o J do português não acorda o modelo | Falar com o J do inglês ("Djárvis"). Ajustar o limiar. Se não bastar, treinar um modelo próprio (cerca de 1 h no Colab), incluindo vozes pt-BR. |
| Outras pessoas falando perto dos óculos | Limiar mais alto e dois quadros seguidos |
| Bateria do ESP com o Wi-Fi transmitindo sempre | Depois, só mandar áudio quando houver som (um VAD simples no ESP) |
| Licença dos modelos prontos do openWakeWord (CC BY-NC-SA, não comercial) | Serve para o trabalho da faculdade. Num produto, precisaríamos treinar um modelo próprio. |
| Android 17 mudar regras de serviço em segundo plano | Testar cedo, na fase 2 |
| Memória: Qwen (1,1 GB) e Parakeet (0,7 GB) carregados juntos | O S25+ tem 12 GB, então deve sobrar |
