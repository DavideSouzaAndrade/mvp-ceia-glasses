#!/bin/bash
# Compila o llama-server para Android (arm64) e coloca no APK como libllama_server.so.
# O Android só deixa o app executar binários da pasta de bibliotecas nativas,
# por isso o nome .so (o app roda como processo filho).
#
# Uso: ./compilar_llama.sh [pasta_do_llama.cpp]
#   sem pasta: clona a versão fixada abaixo em .llama.cpp/
set -e
VERSAO=b12557
SDK=${ANDROID_HOME:-$HOME/Library/Android/sdk}
NDK=${NDK:-$SDK/ndk/29.0.14206865}
CMAKE_DIR=$SDK/cmake/3.22.1/bin
AQUI=$(cd "$(dirname "$0")" && pwd)
SRC=${1:-$AQUI/.llama.cpp}

if [ ! -d "$SRC" ]; then
  git clone --depth 1 --branch $VERSAO https://github.com/ggml-org/llama.cpp.git "$SRC"
fi

cd "$SRC"
"$CMAKE_DIR/cmake" -B build-android -G Ninja -DCMAKE_MAKE_PROGRAM="$CMAKE_DIR/ninja" \
  -DCMAKE_TOOLCHAIN_FILE="$NDK/build/cmake/android.toolchain.cmake" \
  -DANDROID_ABI=arm64-v8a -DANDROID_PLATFORM=android-29 -DANDROID_STL=c++_static \
  -DCMAKE_BUILD_TYPE=Release \
  -DGGML_NATIVE=OFF -DGGML_CPU_ARM_ARCH=armv8.6-a+dotprod+i8mm \
  -DGGML_OPENMP=OFF -DGGML_LLAMAFILE=OFF -DLLAMA_OPENSSL=OFF \
  -DBUILD_SHARED_LIBS=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF \
  -DLLAMA_BUILD_SERVER=ON -DLLAMA_BUILD_APP=OFF -DLLAMA_USE_PREBUILT_UI=OFF
"$CMAKE_DIR/cmake" --build build-android --target llama-server -j "$(sysctl -n hw.ncpu)"

DESTINO="$AQUI/app/src/main/jniLibs/arm64-v8a"
mkdir -p "$DESTINO"
"$NDK/toolchains/llvm/prebuilt/darwin-x86_64/bin/llvm-strip" -o "$DESTINO/libllama_server.so" build-android/bin/llama-server
ls -la "$DESTINO/libllama_server.so"
