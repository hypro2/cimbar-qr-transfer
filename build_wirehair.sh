#!/bin/sh
# Windows용 wirehair.dll을 도커에서 교차 컴파일한다.
#   docker run --rm -v "${PWD}:/w" -w /w ubuntu:24.04 sh build_wirehair.sh
set -e
command -v x86_64-w64-mingw32-g++ >/dev/null || { apt-get update -qq && apt-get install -y -qq g++-mingw-w64-x86-64 >/dev/null; }
cd android/app/src/main/cpp/libcimbar/src/third_party_lib/wirehair
x86_64-w64-mingw32-g++ -shared -static -O3 -msse4.2 -DWIREHAIR_BUILDING -DWIREHAIR_DLL -Iinclude \
  wirehair.cpp WirehairCodec.cpp WirehairTools.cpp gf256.cpp -s -o /w/wirehair.dll
