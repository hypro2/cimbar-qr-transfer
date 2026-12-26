# /// script
# requires-python = ">=3.10"
# dependencies = ["numpy", "zstandard", "customtkinter"]
# ///
"""파일을 cimbar 애니메이션의 화면 한 장씩으로 만든다. libcimbar 디코더(android/, cfc)와 호환. 창은 cimbargui.py.

실행:  uv run cimbarsend.py [파일]        (옆에 wirehair.dll 필요, build.sh 참고)
검증:  python cimbarsend.py --dump 파일 출력폴더 [69|66|68] [1|2]   → 프레임 PNG를 써서 디코더로 확인

데이터 흐름: zstd(파일명 헤더 + 내용) → wirehair 파운틴 조각(헤더 6B) → 화면당 몇 조각
→ Reed-Solomon → 격자의 칸, 칸마다 모양 4비트 + 색 2비트. 규격은 아래 Mode 참고.
"""
import base64
import ctypes
import itertools
import os
import struct
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import zstandard

MAX_SIZE = (1 << 25) - 1     # 헤더의 압축 크기 필드가 25비트
PAD = 8                      # 코드 둘레 검은 여백
GAP = 5                      # cimbar QR 사이 간격 = QR 너비의 1/GAP
WORKERS = min(8, os.cpu_count() or 1)
POOL = ThreadPoolExecutor(WORKERS)  # 화면 그리기와 축소를 나눠 돌린다 (numpy는 GIL을 놓는다)
TEXT_NAME = "cimbar-text.txt"  # 이 이름으로 온 것은 폰 앱이 저장하지 않고 화면에 띄워 복사하게 한다


class Mode:
    """화면 규격. android/의 libcimbar 설정(GridConf.h)과 같아야 한다."""

    def __init__(self, number, cols, rows, chunks, data, parity, offset=9):
        self.number = number                                     # libcimbar mode 번호
        self.cols, self.rows, self.chunks = cols, rows, chunks  # 격자 칸 수, 화면당 조각 수
        self.offset = offset                                     # 첫 칸의 위치(px)
        self.data, self.parity = data, parity                   # Reed-Solomon 블록의 데이터, 패리티
        self.chunk = (cols * rows - 144) * 6 // 8 * data // (data + parity) // chunks  # 모서리 앵커 144칸 제외
        self.block = self.chunk - 6                              # wirehair 블록 (앞 6바이트는 헤더)
        self.inner = cols * 9 + 16, rows * 9 + 16                # 코드 크기
        self.width, self.height = (side + 2 * PAD for side in self.inner)


MODES = {  # 화면에 보이는 이름: 규격. 칸이 클수록 작은 화면에서 잘 읽히고 느리다
    "큰 칸 (느림)": Mode(69, 48, 42, 3, 126, 30),                # 화면당 1116B
    "중간 칸": Mode(66, 80, 69, 6, 135, 33),                     # Bu: 3204B
    "작은 칸 (빠름)": Mode(68, 112, 112, 12, 125, 30, offset=8),  # B: 7428B
}
NORMAL = MODES["중간 칸"]

# ---- 비트맵 (libcimbar bitmap/, MPL 2.0) ----
TILES = (0xfffefcf8f0e0c080, 0x80c0e0f0f8fcfeff, 0xff7f3f1f0f070301, 0x0103070f1f3f7fff,
         0x181818ffff181818, 0x66e7e70000e7e766, 0x3c7ee7c3c3e77e3c, 0x18183c3c7e7effff,
         0xc0f0fcfffffcf0c0, 0xfffcf00000f0fcff, 0xff3f0f00000f3fff, 0xe7e7e7e7c3c38181,
         0x8181c3c3e7e7e7e7, 0x0000c3e77e3c1800, 0x0c1c387070381c0c, 0x1e1e38381c1c7878)
COLORS = ((0, 255, 0), (0, 255, 255), (255, 255, 0), (255, 0, 255))
ANCHOR = "c-muNKmqpu!Qe22`a>M|2S_L5ANvLnEl(^LsPhAm%MYZ736~`AL%1Y`Gn9)OV+;UFKMtA"
ANCHOR_BR = "c-muNKmqpu!Qe22`a>M|2S_L5ANvLnEl*Rf{Qm|Jm+}7(8guF7Ba*@y%0-Pa1^_#l#s>"


def compress(name: str, data: bytes, mode: Mode) -> bytes:
    """파일명을 zstd skippable frame에 넣고 압축한다. 수신 쪽 규격상 조각 하나보다 작으면 채운다."""
    header = b"\x01" + name.encode()
    out = struct.pack("<II", 0x184D2A50, len(header)) + header
    out += zstandard.ZstdCompressor(level=16).compress(data)
    if len(out) < mode.chunk:
        pad = max(9, mode.chunk - len(out) + 1) - 8
        out += struct.pack("<II", 0x184D2A50, pad) + b"\x1b" * pad
    limit = min(MAX_SIZE, mode.block * 62000)  # 작은 QR은 블록 번호(wirehair 상한)에 먼저 걸린다
    if len(out) > limit:
        raise ValueError(f"압축 후 {limit >> 20}MB를 넘습니다. 파일을 나눠 주세요.")
    return out


def load_wirehair():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))  # PyInstaller면 임시 풀림 폴더
    lib = ctypes.CDLL(str(base / ("wirehair.dll" if sys.platform == "win32" else "libwirehair.so")))
    lib.wirehair_init_.argtypes = [ctypes.c_int]
    lib.wirehair_encoder_create.restype = ctypes.c_void_p
    lib.wirehair_encoder_create.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint64, ctypes.c_uint32]
    lib.wirehair_encode.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint32,
                                    ctypes.POINTER(ctypes.c_uint32)]
    lib.wirehair_free.argtypes = [ctypes.c_void_p]
    if lib.wirehair_init_(2) != 0:
        raise RuntimeError("wirehair 초기화 실패")
    return lib


def chunks(payload: bytes, mode: Mode):
    """파운틴 조각을 끝없이 만든다."""
    lib, size = load_wirehair(), len(payload)
    codec = lib.wirehair_encoder_create(None, payload, size, mode.block)  # payload는 codec보다 오래 살아야 함
    if not codec:
        raise RuntimeError("wirehair 인코더 생성 실패")
    encode_id = zlib.crc32(payload) & 0x7F  # 같은 파일을 다시 보내면 수신 쪽이 이어 받는다
    head = bytes([encode_id | (size >> 17 & 0x80), size >> 16 & 255, size >> 8 & 255, size & 255])
    buf, written = ctypes.create_string_buffer(mode.block), ctypes.c_uint32()
    try:
        for block in itertools.count():
            if lib.wirehair_encode(codec, block & 0xFFFF, buf, mode.block, ctypes.byref(written)) != 0:
                raise RuntimeError("wirehair 인코딩 실패")
            if written.value == mode.block:  # 마지막 원본 블록은 짧아서 건너뛴다 (libcimbar와 동일)
                yield head + struct.pack(">H", block & 0xFFFF) + buf.raw
    finally:
        lib.wirehair_free(codec)


def rs_table(data: int, parity: int) -> np.ndarray:
    """RS, GF(256) 0x187, 근 a^1..a^parity. table[위치][바이트] = 패리티 (선형이라 XOR로 합친다)."""
    exp, log = np.zeros(512, np.uint8), np.zeros(256, np.int32)
    x = 1
    for i in range(255):
        exp[i] = exp[i + 255] = x
        log[x] = i
        x = (x << 1) ^ (0x187 if x & 0x80 else 0)

    def mul(a, b):
        return np.where((a != 0) & (b != 0), exp[log[a] + log[b]], 0).astype(np.uint8)

    gen = np.array([1], np.uint8)
    for r in range(1, parity + 1):
        gen = np.append(gen, 0) ^ mul(np.insert(gen, 0, 0), exp[r])
    basis, rem = np.zeros((data, parity), np.uint8), gen[1:]
    for i in range(data - 1, -1, -1):
        basis[i] = rem
        rem = np.append(rem[1:], 0) ^ mul(gen[1:], rem[0])
    return mul(basis[:, None, :], np.arange(256)[None, :, None])


class Renderer:
    def __init__(self, mode: Mode):
        self.mode = mode
        self.parity = rs_table(mode.data, mode.parity)
        cols, rows, (w, h) = mode.cols, mode.rows, mode.inner

        # 칸 위치: 모서리 앵커(6x6칸)를 뺀 위/가운데/아래 영역, 그리고 RS 블록 길이 간격 인터리브
        at = mode.offset
        top = [(c * 9 + 54 + at, r * 9 + at) for r in range(6) for c in range(cols - 12)]
        mid = [(c * 9 + at, r * 9 + 54 + at) for r in range(rows - 12) for c in range(cols)]
        bottom = [(c * 9 + 54 + at, r * 9 + (rows - 6) * 9 + at) for r in range(6) for c in range(cols - 12)]
        cells = np.array(top + mid + bottom) + PAD
        half, step = len(cells) // 2, mode.data + mode.parity
        order = [i + part for part in (0, half) for start in range(step) for i in range(start, half, step)]
        dy, dx = np.mgrid[0:8, 0:8]
        cells = cells[order]
        self.pixels = (cells[:, 1, None] + dy.ravel()) * mode.width + cells[:, 0, None] + dx.ravel()

        shapes = np.unpackbits(np.frombuffer(b"".join(t.to_bytes(8, "big") for t in TILES), np.uint8)).reshape(16, 64)
        self.tiles = (shapes[None, :, :, None] * np.array(COLORS, np.uint8)[:, None, None, :]).reshape(64, 64, 3)

        self.blank = np.zeros((mode.height, mode.width, 3), np.uint8)

        def paste(white, x, y):
            h, w = white.shape
            self.blank[y + PAD:y + PAD + h, x + PAD:x + PAD + w] = white[:, :, None] * 255

        def anchor(text):
            raw = np.frombuffer(zlib.decompress(base64.b85decode(text)), np.uint8)
            return np.unpackbits(raw).reshape(60, 60)

        for x, y in ((0, 0), (0, h - 60), (w - 60, 0)):
            paste(anchor(ANCHOR), x, y)
        paste(anchor(ANCHOR_BR), w - 60, h - 60)
        mid_x, mid_y = w // 2 - 50, h // 2 - 50
        for x, y in ((mid_x, 2), (mid_x, h - 4), (mid_x - 100, h - 4), (mid_x + 100, h - 4)):
            paste(np.ones((2, 100), np.uint8), x, y)
        for x in (2, w - 4):
            paste(np.ones((100, 2), np.uint8), x, mid_y)

    def __call__(self, data: bytes) -> np.ndarray:
        """화면 한 장 분량의 조각들 → RGB 이미지."""
        msg = np.frombuffer(data, np.uint8).reshape(-1, self.mode.data)
        parity = np.bitwise_xor.reduce(self.parity[np.arange(self.mode.data), msg], axis=1)
        bits = np.unpackbits(np.hstack([msg, parity]).ravel())
        # 앞 2/3는 모양(4비트), 뒤 1/3은 색(2비트)
        split = len(bits) * 2 // 3
        values = bits[:split].reshape(-1, 4) @ np.array([8, 4, 2, 1]) + (bits[split:].reshape(-1, 2) @ np.array([32, 16]))
        image = self.blank.copy()
        image.reshape(-1, 3)[self.pixels] = self.tiles[values]
        return image


def png(image: np.ndarray) -> bytes:
    h, w, _ = image.shape
    raw = b"".join(b"\0" + image[y].tobytes() for y in range(h))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 1)) + chunk(b"IEND", b""))


def screen(render: Renderer, gen, count: int) -> np.ndarray:
    """한 화면. cimbar QR이 여러 개면 가로로 놓고, 같은 파운틴 스트림의 이어지는 조각을 나눠 담는다."""
    mode = render.mode
    data = [b"".join(itertools.islice(gen, mode.chunks)) for _ in range(count)]
    if count == 1:
        return render(data[0])
    images = list(POOL.map(render, data))
    gap = np.zeros((mode.height, mode.width // GAP, 3), np.uint8)  # 폰 앱이 가운데를 잘라 나눠 읽는다
    return np.hstack([part for image in images for part in (gap, image)][1:])


def span(mode: Mode, count: int) -> int:
    """screen()의 너비."""
    return mode.width * count + (mode.width // GAP) * (count - 1)


def frames_needed(payload: bytes, mode: Mode, count: int = 1) -> int:
    return -(-(len(payload) // mode.block + 1) // (mode.chunks * count))


def dump(path: Path, out: Path, mode: Mode, count: int = 1):
    """검증용: 앞의 1/3을 일부러 빼고(복구 조각으로만 메워야 함) 프레임 PNG를 쓴다."""
    payload = compress(path.name, path.read_bytes(), mode)
    render, gen = Renderer(mode), chunks(payload, mode)
    out.mkdir(parents=True, exist_ok=True)
    need = frames_needed(payload, mode, count)
    skip = need // 3
    for n in range(need + skip + 3):
        image = screen(render, gen, count)
        if n >= skip:
            (out / f"f{n:05}.png").write_bytes(png(image))
    print(f"compressed={len(payload)} frames={need + 3} (skipped first {skip})")


def resize(image: np.ndarray, width: int, height: int) -> np.ndarray:
    """확대는 최근접(칸 경계가 또렷하게), 축소는 면적 평균."""
    h, w, _ = image.shape
    if (width, height) == (w, h):
        return image
    if width >= w:
        return image[np.arange(height) * h // height][:, np.arange(width) * w // width]

    def taps(src, dst):
        edges = np.arange(dst + 1) * src / dst
        cover = edges[:-1].astype(int)[:, None] + np.arange(int(np.ceil(src / dst)) + 1)  # 출력 1px이 걸치는 입력 px
        weight = np.clip(np.minimum(edges[1:, None], cover + 1) - np.maximum(edges[:-1, None], cover), 0, None)
        total = np.round(np.cumsum(weight / weight.sum(1, keepdims=True), axis=1) * 256)  # 정수 가중치, 합 256
        fixed = np.diff(total, axis=1, prepend=0).astype(np.uint16)
        used = fixed.any(0)
        return np.minimum(cover, src - 1)[:, used].T, fixed[:, used].T

    def mix(a, index, weight):  # 0번 축으로 면적 평균
        out = a.take(index[0], 0) * weight[0][:, None, None]
        for i, k in zip(index[1:], weight[1:]):
            out += a.take(i, 0) * k[:, None, None]
        out += 128
        out >>= 8
        return out.astype(np.uint8)

    (ri, rw), (ci, cw) = taps(h, height), taps(w, width)
    out = np.empty((height, width, 3), np.uint8)

    def band(n):  # 가로 띠 하나. 가로 방향은 뒤집어서 같은 mix로 줄인다
        rows = slice(n * height // WORKERS, (n + 1) * height // WORKERS)
        half = mix(image, ri[:, rows], rw[:, rows])
        out[rows] = mix(half.transpose(1, 0, 2), ci, cw).transpose(1, 0, 2)

    list(POOL.map(band, range(WORKERS)))
    return out


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["--dump"]:
        number = int(args[3]) if len(args) > 3 else NORMAL.number
        mode = next(mode for mode in MODES.values() if mode.number == number)
        dump(Path(args[1]), Path(args[2]), mode, int(args[4]) if len(args) > 4 else 1)
    else:
        import cimbargui

        cimbargui.run(args[0] if args else None)
