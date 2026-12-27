# cimbar 파일 전송

PC 화면에 [cimbar](https://github.com/sz3/cimbar)(컬러 아이콘 코드) 애니메이션을 띄우고 안드로이드 카메라로 비춰 파일을 받는다.
<img width="1920" height="1008" alt="image" src="https://github.com/user-attachments/assets/51333601-93f6-439d-a30d-a92032131aae" />

## 사용

1. 폰에 `dist/cimbarrecv.apk` 설치 (Android 10+, arm64).
2. PC에서 `dist/cimbarsend.exe` 실행 → 왼쪽의 `파일 선택` → 바로 전송 시작. 창의 네 꼭짓점(ㄱ자 손잡이)을 끌어 크기를 조절하면 코드가 따라 커지고 작아진다(꽉 채운 상태에서도 된다). 테마는 왼쪽 아래에서 고른다. 사이드바는 창이 작으면 같이 작아지고, `«`로 접고 `»`로 편다. 코드를 더블클릭(더블탭)하면 그 모니터에 코드만 꽉 채운다(`Esc` 해제).
3. 폰을 가까이 대서 코드가 앱 화면에 가득 차게 비춘다. 완료되면 `Download/`에 저장된다.

칸 크기는 세 가지이고, 받는 앱은 자동으로 알아본다.

| 칸 크기 | 화면당 | 쓰임 |
|---|---|---|
| 큰 칸 (48×42) | 1116B | 폰 화면처럼 코드가 작게 보일 때 |
| 중간 칸 (80×69, 기본) | 3204B | 소형 모니터 |
| 작은 칸 (112×112) | 7428B | 큰 모니터에서 빠르게 |

안 읽히면: 창을 키우고, 초당 화면을 10으로 낮추고, 화면 밝기를 올린다. 압축 후 32MB까지.

## cimbar QR 여러 개

PC 앱의 `cimbar QR 수`를 `2개`로 바꾸면 가로로 나란히 놓고 한 파운틴 스트림을 나눠 보낸다. 화면당 양이 그만큼 늘고, 하나가 안 읽혀도 진행된다. 받는 폰은 **QR이 늘어선 방향으로 길게** 들고(PC 화면은 가로, 폰 화면은 세로) 전부를 화면 가득 비춘다(폰 앱 1.6 이상). 소형 모니터에서는 코드를 더블클릭해 꽉 채운다.

6인치 1080p 모니터를 가정한 모의 시험에서 `큰 칸` 2개는 거리·흐림·번짐·어긋남 모두 읽혔고, `중간 칸` 2개는 흐림·번짐이 있으면 거의 읽히지 않았다.

## 텍스트 보내기

PC 앱의 `텍스트 입력` → 붙여넣기 → `보내기`. 폰에서 받으면 저장하지 않고 바로 클립보드에 복사한 뒤 화면에 띄운다(`다시 복사` 버튼). 폰 앱 1.6 이상이며, 100KB를 넘으면 `Download/cimbar-text.txt`로 저장한다.

## 폰에서 폰으로

1. 두 폰에 같은 `cimbarrecv.apk`(1.4 이상)를 설치한다.
2. 보내는 폰: `파일 보내기` → 파일 선택 → 화면에 코드가 뜬다. `크기` 버튼으로 칸 크기를, `QR` 버튼으로 수(1~2개)를 바꾼다(기본 큰 칸 1개). 세로로 들면 위아래로, 가로로 들면 옆으로 놓인다. QR을 터치하면 전체 화면, 다시 터치하면 해제.
3. 받는 폰: 앱을 켜고 그 화면을 비춘다.

## 구성

| 부분 | 직접 작성 | 가져다 씀 |
|---|---|---|
| PC 송신 (`cimbarsend.py` 규격, `cimbargui.py` 창) | zstd 헤더, Reed-Solomon, 칸 배치, 렌더링, 화면 | wirehair (`wirehair.dll`, BSD), 타일 비트맵 (libcimbar, MPL 2.0) |
| 앱 수신·송신 (`android/`) | 앱, 카메라, 화면, JNI | libcimbar 디코더·인코더 (MPL 2.0), 스레드 디코더 (cfc, MIT) |

화면 규격은 libcimbar mode Bu(66), B(68)와, `android/.../GridConf.h`에 추가한 69(큰 칸)다. PC 앱과 폰 앱의 버전을 맞춰야 한다.

## 빌드

```powershell
docker run --rm -v "${PWD}:/w" -w /w ubuntu:24.04 sh build_wirehair.sh
```

```powershell
.\compile.bat
```

```powershell
cd android; $env:JAVA_HOME="C:\Program Files\Eclipse Adoptium\jdk-21.0.13.10002-hotspot"; .\gradlew.bat assembleDebug
```

APK 빌드에는 Android SDK(platform 35, NDK 27.2.12479018, CMake 3.22.1)와 `android/local.properties`의 `sdk.dir`이 필요하다.

## 출처와 라이선스

직접 작성한 코드는 [MIT](LICENSE)다. 아래에서 가져온 코드는 각자의 라이선스를 그대로 따른다.

### 저장소에 들어 있는 코드

| 출처 | 쓴 곳 | 라이선스 |
|---|---|---|
| [libcimbar](https://github.com/sz3/libcimbar) (sz3) | `android/app/src/main/cpp/libcimbar/` 디코더·인코더(일부만 가져오고 `GridConf.h`에 69 규격 추가), `cimbarsend.py`의 타일 비트맵 | [MPL 2.0](android/app/src/main/cpp/libcimbar/LICENSE) |
| [cfc](https://github.com/sz3/cfc) (sz3) | `MultiThreadedDecoder.h` (필요한 만큼만 남겨 수정) | [MIT](android/app/src/main/cpp/LICENSE.cfc) |
| [cfc](https://github.com/sz3/cfc) (sz3) | 스레드 풀 `android/app/src/main/cpp/concurrent/` | MPL 2.0 (파일 머리말) |

libcimbar에 함께 들어 있는 라이브러리(`libcimbar/src/third_party_lib/`):

| 라이브러리 | 저작권 | 라이선스 |
|---|---|---|
| [wirehair](android/app/src/main/cpp/libcimbar/src/third_party_lib/wirehair/LICENSE) | Christopher A. Taylor | BSD 3-Clause |
| [zstd](android/app/src/main/cpp/libcimbar/src/third_party_lib/zstd/LICENSE) | Meta Platforms | BSD (GPL 2.0과 이중 라이선스 중 BSD 선택) |
| [libcorrect](android/app/src/main/cpp/libcimbar/src/third_party_lib/libcorrect/LICENSE) | Brian Armstrong | BSD 3-Clause |
| [libpopcnt](android/app/src/main/cpp/libcimbar/src/third_party_lib/libpopcnt/LICENSE) | Kim Walisch, Wojciech Muła | BSD 2-Clause |
| [concurrentqueue](android/app/src/main/cpp/libcimbar/src/third_party_lib/concurrentqueue/LICENSE.md) | Cameron Desrochers | Simplified BSD |
| [{fmt}](android/app/src/main/cpp/libcimbar/src/third_party_lib/fmt/LICENSE) | Victor Zverovich | MIT |
| [stb](android/app/src/main/cpp/libcimbar/src/third_party_lib/stb/LICENSE) | Sean Barrett | MIT 또는 퍼블릭 도메인 |
| [intx](android/app/src/main/cpp/libcimbar/src/third_party_lib/intx/LICENSE) | intx 저자들 | Apache 2.0 |
| [base91](android/app/src/main/cpp/libcimbar/src/third_party_lib/base91/LICENSE) | r-lyeh | zlib |

### 빌드할 때 받아 APK·exe에 함께 담기는 것

| 대상 | 라이브러리 (라이선스) |
|---|---|
| APK | [OpenCV](https://github.com/opencv/opencv) (Apache 2.0), [AndroidX Activity·CameraX](https://developer.android.com/jetpack/androidx) (Apache 2.0), LLVM libc++ (Apache 2.0 with LLVM exception) |
| exe | [Python](https://docs.python.org/3/license.html) (PSF), [Tcl/Tk](https://www.tcl-lang.org/software/tcltk/license.html) (Tcl/Tk License), [NumPy](https://github.com/numpy/numpy) (BSD 3-Clause), [python-zstandard](https://github.com/indygreg/python-zstandard) (BSD 3-Clause), [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) (MIT), [darkdetect](https://github.com/albertosottile/darkdetect) (BSD 3-Clause), [packaging](https://github.com/pypa/packaging) (Apache 2.0 또는 BSD), [PyInstaller](https://github.com/pyinstaller/pyinstaller) 부트로더 (GPL 2.0, 결과물 배포를 허용하는 예외 조항) |

### 참고한 프로젝트

- [cimbar](https://github.com/sz3/cimbar): 컬러 아이콘 코드 형식 (MIT, Copyright (c) 2020 Stephen Zimmerman).
- [txqr](https://github.com/divan/txqr): 화면 애니메이션을 카메라로 받는 아이디어 참고, 코드는 쓰지 않음 (MIT, Copyright (c) 2019 Ivan Danyliuk).
