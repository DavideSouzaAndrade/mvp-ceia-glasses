#!/bin/bash
# Roda no Mac, com o celular no cabo. Copia para o Termux:
#   ~/stt/: escuta.py, testar_modelos.py, ponte.py, ponte_stream.py
#   ~/models/openwakeword/   (openWakeWord + Silero VAD)
#   ~/stt/audios_teste/      (WAVs de teste)
set -e
D=$(cd "$(dirname "$0")" && pwd)
T=/data/local/tmp/escuta
H=/data/data/com.termux/files/home
adb shell "rm -rf $T && mkdir -p $T"
adb push "$D/escuta.py" "$D/testar_modelos.py" "$D/ponte.py" "$D/ponte_stream.py" "$D/modelos_oww" "$D/audios_teste" $T/ >/dev/null
adb shell "run-as com.termux sh -c 'mkdir -p $H/models/openwakeword $H/stt/audios_teste &&
  cp $T/escuta.py $T/testar_modelos.py $T/ponte.py $T/ponte_stream.py $H/stt/ &&
  cp $T/modelos_oww/*.onnx $H/models/openwakeword/ &&
  cp $T/audios_teste/*.wav $H/stt/audios_teste/'"
adb shell "rm -rf $T"
adb push "$D/iniciar_oculos.sh" /data/local/tmp/ >/dev/null && adb shell "run-as com.termux cp /data/local/tmp/iniciar_oculos.sh $H/" && adb shell rm /data/local/tmp/iniciar_oculos.sh
echo "Pronto. No Termux: bash ~/iniciar_oculos.sh"
