# Resumo: llama-server no Galaxy S25+ para o ESP32

Data dos testes: 02/11/2026

Objetivo: rodar um LLM pequeno no Termux do celular como servidor HTTP compatível com a API da OpenAI. Um ESP32 vai chamar esse servidor pelo hotspot do próprio celular e mostrar a resposta num display.

## Aparelho

| Item | Valor |
|---|---|
| Modelo | SM-S936B (Galaxy S25+) |
| Android | 17, arm64-v8a |
| RAM | 11,4 GB no total (~4,2 GB livres na hora da verificação) |
| Armazenamento livre | 76 GB |

## Passo a passo e resultados

### 1. Termux

- Instalado pelo ADB a partir das releases do GitHub: `v0.118.3`, arquivo `termux-app_v0.118.3+github-debug_arm64-v8a.apk`.
- O SHA-256 (`72fdb596045116bf5ba1b5bdf5b26fddb9acc0bd074ad9f2da9eb0ae85e83a4e`) confere com o publicado na release.
- A primeira tentativa foi recusada (`INSTALL_FAILED_VERIFICATION_FAILURE`). A segunda passou.
- Está instalado no perfil principal, não na Pasta Segura.
- Atualizações futuras devem vir sempre do GitHub. O F-Droid usa outra assinatura e não instala por cima.

### 2. Atualização (`pkg update && pkg upgrade`)

- Terminou sem erros (17:48–17:50). Os 83 pacotes estão com status "install ok installed".
- O `curl` 8.23.0 já veio instalado.

### 3. llama.cpp

- O pacote `llama-cpp` existe no repositório do Termux. Também aparecem `llama-cpp-backend-opencl`, `llama-cpp-backend-vulkan`, `ollama` e `ollama-backend-vulkan`.
- Instalado com `pkg install llama-cpp`.
- `llama-server --version`:
  ```
  version: 0.8.0 (build 0, commit unknown)
  built with Clang 21.0.0 for Android aarch64
  ```
- O checksum do binário confere com o do pacote.
- Flags confirmadas no `--help`: `-m`, `--host`, `--port`, `-c`, `-t`, `--api-key`. A porta padrão é 9931, por isso o comando passa `--port 8080`.

### 4. Modelo

- `qwen2.5-1.5b-instruct-q4_k_m.gguf`, com 1.117.320.736 bytes.
- O SHA-256 (`6a1a2eb6d15622bf3c96857206351ba97e1af16c30d7a74ee38970e434e9407e`) confere com o publicado no Hugging Face.
- A alternativa menor (Qwen2.5 0.5B Instruct Q4_K_M, 491 MB) não foi baixada porque não foi necessária.

### 5. Servidor

O servidor subiu e mostrou `listening on http://0.0.0.0:8080`. Comando final recomendado:

```
llama-server -m ~/models/qwen2.5-1.5b-instruct-q4_k_m.gguf --host 0.0.0.0 --port 8080 -c 2048 -t 5
```

### 6. Teste local

Feito pelo túnel ADB até a porta 8080 do celular (`adb forward tcp:8080 tcp:8080`).

- `/health` respondeu `{"status":"ok"}`.
- "O que é um ESP32?" → *"Um ESP32 é um microcontrolador Wi-Fi e Bluetooth com hardware integrado."*

### 7. Velocidade

Os valores vêm do campo `timings` das respostas da API. É a mesma medida que aparece no log do `llama-server`. Todas as rodadas geraram 200 tokens.

| Threads | Rodadas (tok/s) | Mediana | Temperatura / status térmico |
|---|---|---|---|
| 4 | 34,5 · 32,0 | ~33 | não medido |
| **5** | 40,1 · 37,2 · 26,2 · 36,2 · 32,0 | **36,2** | 36 °C / 0 |
| 6 | 42,1 · 39,0 · 31,1 · 28,1 · 26,4 | 31,1 | 39,5 °C / 1 (limitação leve) |

Fiquei com `-t 5`: é o mais rápido de forma sustentada e esquenta menos. O `-t 6` começa mais rápido, mas cai a cada rodada e chegou a ativar a limitação térmica. A leitura do prompt ficou entre ~40 e 78 tok/s.

### 8. Tela apagada (wake lock e bateria)

**Não foi feito.** A otimização de bateria do Termux continua ativa e o `termux-wake-lock` não foi rodado. Pulamos porque o teste de rede tinha prioridade.

### 9. Rede pelo hotspot

- IP do celular: `10.233.1.187` (interface `swlan0`). IP do Mac: `10.233.1.132`.
- `curl http://10.233.1.187:8080/health` → `{"status":"ok"}`, HTTP 200 em 0,05 s.

| Estado do Termux | Geração | Tempo total da resposta |
|---|---|---|
| Em segundo plano | 0,3 tok/s | 76,6 s |
| Na tela | 48,6 e 45,6 tok/s | 0,87 e 0,62 s |

## O que aprendemos

- **O Termux precisa ficar aberto na tela.** Em segundo plano, o Android coloca o `llama-server` no grupo "background": só 4 dos 8 núcleos (0-1, 4-5) e com prioridade baixa. Com o Termux na tela, ele vai para o grupo "top-app" e usa os 8 núcleos.
- O wake lock provavelmente não resolve isso, porque ele só impede o processador de dormir. Não testei.
- Para manter a tela ligada durante o uso: aumentar o tempo para a tela apagar, ou ativar "Permanecer ativo" nas Opções do desenvolvedor (mantém a tela ligada enquanto o celular carrega).
- O IP do hotspot pode mudar quando você desliga e liga o hotspot. No ESP32, use `WiFi.gatewayIP()` em vez de fixar o IP: como o celular é o gateway, o endereço sempre bate.
- O modelo 1.5B às vezes erra. Numa das respostas ele disse que o ESP32 é RISC-V, mas o ESP32 original usa Xtensa.

## Pendências

- Testar com o ESP32.
- Fazer o passo 8 só se for usar com a tela apagada. Pelo que vimos, a velocidade cai mesmo assim.
- O servidor está sem senha, aberto para quem estiver no hotspot. Dá para usar `--api-key` e convém encerrar com Ctrl+C ao terminar.
- O túnel ADB (`tcp:8080`) continua ativo no Mac. Para remover: `adb forward --remove tcp:8080`.
