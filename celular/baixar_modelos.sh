#!/bin/bash
# Baixa os modelos do openWakeWord ("hey jarvis") e o Silero VAD para celular/modelos_oww/.
# Os modelos ficam fora do git (licença dos modelos prontos do openWakeWord: CC BY-NC-SA 4.0).
set -e
D="$(cd "$(dirname "$0")" && pwd)/modelos_oww"
mkdir -p "$D" && cd "$D"
for f in melspectrogram.onnx embedding_model.onnx hey_jarvis_v0.1.onnx; do
  curl -sSfL -o "$f" "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/$f"
done
curl -sSfL -o silero_vad.onnx https://github.com/snakers4/silero-vad/raw/master/src/silero_vad/data/silero_vad.onnx
shasum -a 256 *.onnx
