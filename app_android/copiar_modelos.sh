#!/bin/bash
# Copia os modelos que já estão no Termux para dentro do app (pasta files/models).
# Precisa do celular no cabo, do Termux (build de debug) e do app de debug instalados.
#   files/models/qwen2.5-1.5b-instruct-q4_k_m.gguf
#   files/models/parakeet/      (nemo128, encoder, decoder_joint, vocab)
#   files/models/openwakeword/  (melspectrogram, embedding, hey_jarvis, silero_vad)
set -e
T=/data/local/tmp/modelos_oculos
TH=/data/data/com.termux/files/home/models
APP=br.iot.oculos
adb shell "rm -rf $T && mkdir -p $T/parakeet $T/openwakeword && chmod -R 755 $T"
copiar() {  # origem_no_termux destino_relativo
  adb shell "run-as com.termux cat $TH/$1 > $T/$2 && chmod 644 $T/$2"
  echo "  $2"
}
echo "Copiando do Termux..."
copiar qwen2.5-1.5b-instruct-q4_k_m.gguf qwen2.5-1.5b-instruct-q4_k_m.gguf
for f in nemo128.onnx encoder-model.int8.onnx decoder_joint-model.int8.onnx vocab.txt config.json; do
  copiar parakeet-tdt-0.6b-v3-int8/$f parakeet/$f
done
for f in melspectrogram.onnx embedding_model.onnx hey_jarvis_v0.1.onnx silero_vad.onnx; do
  copiar openwakeword/$f openwakeword/$f
done
echo "Colocando no app..."
adb shell "run-as $APP sh -c 'mkdir -p files/models && cp -r $T/* files/models/ && ls -laR files/models'"
adb shell "rm -rf $T"
