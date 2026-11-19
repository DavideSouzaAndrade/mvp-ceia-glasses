#!/data/data/com.termux/files/usr/bin/bash
# Sobe tudo o que os óculos usam, em segundo plano:
#   llama-server (porta 8080) e ponte_stream.py (5001 escuta contínua, 5000 /ask)
# Uso no Termux:  bash ~/iniciar_oculos.sh
# Parar:          bash ~/iniciar_oculos.sh parar
pkill -f ponte_stream.py; pkill -f "stt/ponte.py"; pkill llama-server
[ "$1" = "parar" ] && { echo "parado"; exit 0; }
sleep 1
# Processos iniciados pelo cabo (adb run-as) não podem ser parados daqui.
if curl -s -m 1 http://127.0.0.1:5000/ | grep -q ok; then
  echo "Já tem uma ponte rodando (iniciada pelo cabo). Nada a fazer: pode testar."
  exit 0
fi

# Mantém a CPU acordada com a tela apagada (o Termux mostra isso na notificação).
[ -z "$SEM_WAKELOCK" ] && command -v termux-wake-lock >/dev/null && termux-wake-lock

nohup llama-server -m ~/models/qwen2.5-1.5b-instruct-q4_k_m.gguf --host 0.0.0.0 --port 8080 \
  -c 2048 -t 5 > ~/llama.log 2>&1 < /dev/null &
for i in $(seq 1 30); do curl -s -m 1 http://127.0.0.1:8080/health | grep -q ok && break; sleep 1; done

cd ~/stt && nohup python -u ponte_stream.py > ~/stt/ponte_stream.log 2>&1 < /dev/null &
for i in $(seq 1 20); do grep -q "Escuta contínua" ~/stt/ponte_stream.log 2>/dev/null && break; sleep 1; done

echo "llama-server: $(curl -s -m 2 http://127.0.0.1:8080/health)"
grep -v -i warning ~/stt/ponte_stream.log | tail -3
echo "Log ao vivo: tail -f ~/stt/ponte_stream.log"
