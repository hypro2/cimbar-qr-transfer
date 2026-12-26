"""cimbarsend의 창. 왼쪽 사이드바(CustomTkinter) + 코드 화면 / 텍스트 입력."""
import ctypes
import itertools
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, font, messagebox
from pathlib import Path

import customtkinter as ctk

from cimbarsend import MODES, NORMAL, TEXT_NAME, Renderer, chunks, compress, frames_needed, resize, screen, span

MIN_SCALE = 0.5  # 최소 창 크기를 정하는 QR 1개의 표시 배율
SIDE_FULL, SIDE_MIN = 660, 0.7  # 사이드바가 다 커지는 창 너비(배율 100% 기준), 가장 작은 배율
FONTS = ("Pretendard", "Noto Sans KR", "Segoe UI Variable Text", "Segoe UI", "Malgun Gothic")
# 색: (밝은 테마, 어두운 테마)
ACCENT, ACCENT_HOVER, SOFT = ("#0064FF", "#3182F6"), ("#0050CC", "#1B64DA"), ("#E8F3FF", "#1B2A4A")
SIDEBAR, PAGE, LINE = ("#F2F4F6", "#191F28"), ("#FFFFFF", "#232A36"), ("#E5E8EB", "#2B3240")
TEXT, MUTED = ("#333D4B", "#E5E8EB"), ("#6B7684", "#8B95A1")
GRIP = "#8B95A1"


def monitor_rect(hwnd: int, work: bool = False) -> tuple[int, int, int, int]:
    """창이 놓인 모니터(work면 작업 표시줄을 뺀 영역)의 (x, y, 너비, 높이). Tk의 -fullscreen은 항상 주 모니터라 직접 구한다."""
    from ctypes import wintypes

    class Info(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT), ("work", wintypes.RECT),
                    ("flags", wintypes.DWORD)]

    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.restype = wintypes.HMONITOR
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(Info)]
    info = Info(size=ctypes.sizeof(Info))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
    r = info.work if work else info.monitor
    return r.left, r.top, r.right - r.left, r.bottom - r.top


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=PAGE)  # 모니터별 배율 인식은 CTk가 켠다 (안 켜면 코드가 흐려진다)
        self.title("cimbar 파일 송신")
        family = next((name for name in FONTS if name in set(font.families(self))), "Segoe UI")
        self.body, self.small = ctk.CTkFont(family, 13), ctk.CTkFont(family, 11)
        self.big, self.heading = ctk.CTkFont(family, 20, "bold"), ctk.CTkFont(family, 15, "bold")
        self.renderers = {mode: Renderer(mode) for mode in MODES.values()}
        self.fps, self.cell, self.codes = tk.StringVar(value="15"), tk.StringVar(value="중간 칸"), tk.StringVar(value="1개")
        self.status = tk.StringVar(value="파일을 선택하세요  (코드를 더블클릭하면 꽉 채우기)")
        self.label = self.load = self.gen = self.job = self.photo = None  # 보내는 것의 이름, 내용, 조각 흐름
        self.mode, self.count, self.sent, self.need, self.began = NORMAL, 1, 0, 0, 0.0
        self.ticket = 0          # 올라가면 준비 중이던 전송은 버린다
        self.restore = None      # 꽉 채우기 전의 창 위치
        self.grabbed = None      # 꼭짓점을 잡았을 때의 (마우스 x, y, 창 너비, 높이, x, y)
        self.screen_key = None   # (모니터, 배율)
        self.collapsed = False   # 사이드바를 접었는지
        self.side_zoom = 1.0     # 창 크기에 맞춘 사이드바 배율
        self.theme = tk.StringVar(value="System")
        self.side_body, self.side_small = ctk.CTkFont(family, 13), ctk.CTkFont(family, 11)

        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(1, weight=1)
        self._build_send_page()
        self._build_text_page()
        self._build_sidebar()
        self.select("send")
        self._fit()
        self.bind("<Escape>", lambda _: self.fill(False))

    # ---- 화면 구성 ----
    def _button(self, parent, text, command, kind="plain", font=None, **kw):
        fg, hover, color = {"primary": (ACCENT, ACCENT_HOVER, ("#FFFFFF", "#FFFFFF")), "plain": (LINE, SOFT, TEXT),
                            "nav": ("transparent", LINE, TEXT)}[kind]
        return ctk.CTkButton(parent, text=text, command=command, font=font or self.body, corner_radius=8, fg_color=fg,
                             hover_color=hover, text_color=color, **kw)

    def _caption(self, parent, text, font=None):
        return ctk.CTkLabel(parent, text=text, font=font or self.small, text_color=MUTED, height=18)

    def _menu(self, parent, variable, values, command=None):
        return ctk.CTkOptionMenu(parent, variable=variable, values=values, command=command, font=self.side_body,
                                 dropdown_font=self.side_body, corner_radius=8, fg_color=LINE, button_color=LINE,
                                 button_hover_color=SOFT, text_color=TEXT)

    def _page(self):
        page = ctk.CTkFrame(self, corner_radius=0, fg_color="transparent")
        page.grid_columnconfigure(0, weight=1)
        page.grid_rowconfigure(1, weight=1)
        return page

    def _build_send_page(self):
        self.send_page = self._page()
        self.head = ctk.CTkFrame(self.send_page, corner_radius=0, fg_color="transparent")
        self.head.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(self.head, textvariable=self.status, font=self.body, text_color=TEXT, anchor="w").pack(
            fill="x", padx=12, pady=(6, 2))
        self.progress = ctk.CTkProgressBar(self.head, height=4, progress_color=ACCENT, fg_color=LINE)
        self.progress.pack(fill="x", padx=12, pady=(0, 8))
        self.progress.set(0)
        self.canvas = tk.Canvas(self.send_page, bg="black", highlightthickness=0,
                                width=NORMAL.width + 32, height=NORMAL.height + 32)
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.canvas.bind("<Double-Button-1>", lambda _: self.fill(not self.restore))

    def _build_text_page(self):
        self.text_page = self._page()
        ctk.CTkLabel(self.text_page, text="보낼 텍스트", font=self.heading, text_color=TEXT).grid(
            row=0, column=0, sticky="w", padx=20, pady=(16, 8))
        self.box = ctk.CTkTextbox(self.text_page, font=self.body, wrap="word", undo=True, corner_radius=12,
                                  border_width=1, border_color=LINE, fg_color=SIDEBAR, text_color=TEXT)
        self.box.grid(row=1, column=0, sticky="nsew", padx=20)
        actions = ctk.CTkFrame(self.text_page, fg_color="transparent")
        actions.grid(row=2, column=0, sticky="ew", padx=24, pady=(12, 22))
        self._caption(actions, "Ctrl+V로 붙여넣고 보내면 폰에서 복사할 수 있습니다").pack(side="left")
        self._button(actions, "보내기", self.submit, "primary", width=96).pack(side="right")
        self._button(actions, "지우기", lambda: self.box.delete("1.0", "end"), width=72).pack(side="right", padx=8)

    def _put(self, widget, padx=12, pady=0, **pack):
        """사이드바에 놓고, 배율을 바꿀 때 쓸 원래 크기를 적어 둔다."""
        self.side_items.append((widget, widget.cget("width"), widget.cget("height"), padx, pady, pack))
        widget.pack(padx=padx, pady=pady, **pack)
        return widget

    def _build_sidebar(self):
        self.sidebar = ctk.CTkFrame(self, corner_radius=0, fg_color=SIDEBAR)  # 스크롤 없이, 창에 맞춰 통째로 줄인다
        self.sidebar.grid(row=0, column=0, sticky="nsew")
        side, body, small = self.sidebar, self.side_body, self.side_small
        self.side_items = []
        title = self._put(ctk.CTkFrame(side, fg_color="transparent"), pady=(16, 0), fill="x")
        self._put(ctk.CTkLabel(title, text="cimbar", font=self.big, text_color=ACCENT), padx=4, side="left")
        self._put(self._button(title, "«", self.toggle_sidebar, "nav", font=body, width=28), padx=0, side="right")
        self._put(self._caption(side, "화면으로 보내는 파일 전송", small), padx=16, pady=(0, 12), anchor="w")
        self.tabs = {}
        for key, text in (("send", "전송 화면"), ("text", "텍스트 입력")):
            self.tabs[key] = self._put(self._button(side, text, lambda k=key: self.select(k), "nav", font=body,
                                                    anchor="w", height=36), pady=2, fill="x")
        self._put(self._button(side, "파일 선택", self.choose, "primary", font=body, height=40), pady=(14, 8), fill="x")
        row = self._put(ctk.CTkFrame(side, fg_color="transparent"), fill="x")
        for text, command, pad in (("처음부터", self.start, (0, 3)), ("정지", self.halt, (3, 0))):
            self._put(self._button(row, text, command, font=body, width=64), padx=pad, side="left", expand=True, fill="x")
        for label, variable, values, command in (
                ("칸 크기", self.cell, list(MODES), lambda _: self.start()),
                ("cimbar QR 수", self.codes, ["1개", "2개"], self.change_count),
                ("초당 화면", self.fps, ["8", "10", "15", "20", "30"], None),
                ("테마", self.theme, ["System", "Light", "Dark"], ctk.set_appearance_mode)):
            self._put(self._caption(side, label, small), padx=16, pady=(12, 2), anchor="w")
            self._put(self._menu(side, variable, values, command), pady=(0, 10 if variable is self.theme else 0), fill="x")
            if variable is self.codes:
                self._put(self._caption(side, "2개는 폰을 가로로", small), padx=16, anchor="w")
        self.rail = ctk.CTkFrame(self, corner_radius=0, fg_color=SIDEBAR)  # 접었을 때 남는 띠
        self._button(self.rail, "»", self.toggle_sidebar, "nav", width=28).pack(padx=6, pady=16)
        self.rail.grid(row=0, column=0, sticky="nsew")
        self.rail.grid_remove()

    def toggle_sidebar(self):
        self.collapsed = not self.collapsed
        self._show_sidebar()
        self._limit()

    def _show_sidebar(self):
        shown, hidden = (self.rail, self.sidebar) if self.collapsed else (self.sidebar, self.rail)
        hidden.grid_remove()
        shown.grid()

    def _fit_sidebar(self):
        """창이 낮거나 좁으면 사이드바를 통째로 줄인다. 5% 단위라 끄는 동안 덜 떨린다."""
        zoom = ctk.ScalingTracker.get_window_scaling(self)
        k = min(self.winfo_height() / zoom / self.side_height, self.winfo_width() / zoom / SIDE_FULL, 1)
        k = max(SIDE_MIN, int(k * 20) / 20)
        if k == self.side_zoom:
            return
        self.side_zoom = k

        def scaled(value):
            return tuple(round(v * k) for v in value) if isinstance(value, tuple) else round(value * k)

        self.side_body.configure(size=scaled(13))
        self.side_small.configure(size=scaled(11))
        self.big.configure(size=scaled(20))
        for widget, width, height, padx, pady, pack in self.side_items:
            widget.configure(width=scaled(width), height=scaled(height))
            widget.pack(padx=scaled(padx), pady=scaled(pady), **pack)
        self._limit()

    def _limit(self):
        """최소 창 크기 = 사이드바 + QR 1개를 최소 배율로. 펼친 사이드바는 가장 작은 배율로 다 들어가야 한다.
        CTk의 minsize는 배율을 곱하므로 나눠 넘긴다."""
        self.update_idletasks()
        zoom = ctk.ScalingTracker.get_window_scaling(self)
        height = self.head.winfo_reqheight() + round(NORMAL.height * MIN_SCALE) + 32
        if not self.collapsed:
            height = max(height, round(self.side_height * SIDE_MIN * zoom))
        self.low = (self.grid_bbox(0, 0)[2] + round(NORMAL.width * MIN_SCALE) + 32, height)
        self.minsize(round(self.low[0] / zoom), round(self.low[1] / zoom))

    def _fit(self):
        """처음 창 크기, 최소 크기, 꼭짓점 손잡이. CTk의 geometry는 배율을 곱하므로 실제 픽셀을 나눠 넘긴다."""
        self.update_idletasks()
        zoom = ctk.ScalingTracker.get_window_scaling(self)
        self.geometry(f"{round(self.winfo_reqwidth() / zoom)}x{round(self.winfo_reqheight() / zoom)}")
        self.side_height = self.sidebar.winfo_reqheight() / zoom  # 배율 1일 때 사이드바 내용 높이
        self._limit()

        length, thick = round(28 * zoom), min(round(7 * zoom), 12)  # thick는 코드 여백 16px보다 작게
        for right, bottom in ((False, False), (True, False), (False, True), (True, True)):
            anchor = ("s" if bottom else "n") + ("e" if right else "w")
            cursor = "size_nw_se" if right == bottom else "size_ne_sw"
            for width, height in ((length, thick), (thick, length)):  # ㄱ자 모양
                bar = tk.Frame(self, bg=GRIP, cursor=cursor)
                bar.place(relx=int(right), rely=int(bottom), anchor=anchor, width=width, height=height)
                bar.bind("<ButtonPress-1>", self._grab)
                bar.bind("<B1-Motion>", lambda e, r=right, b=bottom: self._drag(e, r, b))
        self.after(300, self._watch)

    def select(self, key):
        pages = {"send": self.send_page, "text": self.text_page}
        for page in pages.values():
            page.grid_forget()
        pages[key].grid(row=0, column=1, sticky="nsew")
        for name, tab in self.tabs.items():
            tab.configure(fg_color=SOFT if name == key else "transparent", text_color=ACCENT if name == key else TEXT)
        if key == "text":
            self.box.focus_set()

    # ---- 창 크기와 위치 (CTk 배율을 거치지 않는 wm_*: 실제 픽셀) ----
    def window_rect(self):
        """(너비, 높이, x, y)"""
        return tuple(int(v) for v in re.split("[x+]", self.wm_geometry()))

    def fill(self, on):
        """코드만 남기고 창이 있는 모니터를 채운다 (소형 모니터용)."""
        if on == bool(self.restore):
            return
        if on:
            x, y, w, h = monitor_rect(self.winfo_id())
            self.restore = self.wm_geometry()
            self.sidebar.grid_remove()
            self.rail.grid_remove()
            self.head.grid_remove()
            self.overrideredirect(True)  # 제목줄 제거
            self.wm_geometry(f"{w}x{h}+{x}+{y}")
            self.focus_force()  # Esc를 받으려면 필요
        else:
            self.overrideredirect(False)
            self.wm_geometry(self.restore)
            self.restore = None
            self._show_sidebar()
            self.head.grid()

    def change_count(self, _=None):
        """QR이 여러 개면 넓어져서 창 너비를 맞춘다. 모니터를 넘지 않는다."""
        self.select("send")
        self.update_idletasks()
        x, _, screen_w, _ = monitor_rect(self.winfo_id())
        _, height, left, top = self.window_rect()
        count = int(self.codes.get()[0])
        wide = span(MODES[self.cell.get()], count) if count > 1 else NORMAL.width
        width = min(screen_w, self.winfo_width() - self.send_page.winfo_width() + wide + 32)
        self.wm_geometry(f"{width}x{height}+{max(x, min(left, x + screen_w - width))}+{top}")
        self.start()

    def _grab(self, event):
        self.grabbed = (event.x_root, event.y_root, *self.window_rect())

    def _drag(self, event, right, bottom):
        """끄는 꼭짓점의 맞은편을 둔 채 창 크기를 바꾼다 (꽉 채운 상태에서도)."""
        x0, y0, w, h, left, top = self.grabbed
        width = max(self.low[0], w + (event.x_root - x0 if right else x0 - event.x_root))
        height = max(self.low[1], h + (event.y_root - y0 if bottom else y0 - event.y_root))
        self.wm_geometry(f"{width}x{height}+{left if right else left + w - width}+{top if bottom else top + h - height}")

    def _watch(self):
        """사이드바를 창 크기에 맞춘다. 배율이 다른 모니터로 옮기면 CTk가 창을 키워 화면을 넘으므로, CTk가 끝난 뒤 안으로 줄인다."""
        if not self.restore:
            self._fit_sidebar()
            key = (monitor_rect(self.winfo_id(), work=True), ctk.ScalingTracker.get_window_scaling(self))
            if key != self.screen_key:
                self.screen_key = key
                self.after(1500, self._shrink_to_monitor)
        self.after(300, self._watch)

    def _shrink_to_monitor(self):
        if self.restore or self.state() != "normal":
            return
        x, y, w, h = monitor_rect(self.winfo_id(), work=True)
        width, height, left, top = self.window_rect()
        title = max(0, self.winfo_rooty() - self.winfo_y())
        if width > w or height > h - title:
            width, height = min(width, w), min(height, h - title)
            left, top = max(x, min(left, x + w - width)), max(y, min(top, y + h - title - height))
            self.wm_geometry(f"{width}x{height}+{left}+{top}")

    # ---- 전송 ----
    def transmit(self, label, load):
        """load()는 (파일명, 내용)을 돌려준다. 처음부터/크기 변경 때 다시 부른다."""
        self.label, self.load = label, load
        self.select("send")
        self.start()

    def send_file(self, path: Path):
        self.transmit(path.name, lambda: (path.name, path.read_bytes()))

    def choose(self):
        if chosen := filedialog.askopenfilename():
            self.send_file(Path(chosen))

    def submit(self):
        if text := self.box.get("1.0", "end-1c"):
            data = text.encode()
            self.transmit(f"텍스트 {len(text)}자", lambda: (TEXT_NAME, data))

    def stop(self):
        self.ticket += 1
        if self.job:
            self.after_cancel(self.job)
            self.job = None

    def halt(self):
        self.stop()
        if self.load:
            self.status.set(f"{self.label} · 정지")

    def start(self):
        self.stop()
        if not self.load:
            return
        mode, count, load, ticket = MODES[self.cell.get()], int(self.codes.get()[0]), self.load, self.ticket
        self.status.set("압축 중...")
        self.progress.set(0)

        def prepare():  # 큰 파일은 압축과 wirehair 준비가 오래 걸려, 창이 멈추지 않게 따로 돈다
            try:
                payload = compress(*load(), mode)
                gen = chunks(payload, mode)
                gen = itertools.chain([next(gen)], gen)
                done = (self._play, ticket, mode, count, gen, frames_needed(payload, mode, count))
            except (OSError, ValueError, RuntimeError) as e:
                done = (self._fail, ticket, str(e))
            self.after(0, *done)

        threading.Thread(target=prepare, daemon=True).start()

    def _play(self, ticket, mode, count, gen, need):
        if ticket == self.ticket:
            self.mode, self.count, self.gen, self.need = mode, count, gen, need
            self.sent, self.began = 0, time.perf_counter()
            self._tick()

    def _fail(self, ticket, message):
        if ticket == self.ticket:
            self.status.set("파일을 선택하세요")
            messagebox.showerror("전송 불가", message)

    def _tick(self):
        started = time.perf_counter()
        w, h = self.canvas.winfo_width(), self.canvas.winfo_height()
        mode, rate = self.mode, int(self.fps.get())
        wide = span(mode, self.count)
        scale = max(0.1, min((w - 32) / wide, (h - 32) / mode.height))  # 창 크기를 따라간다. 잘리지 않게 다 넣는다
        cw, ch = round(wide * scale), round(mode.height * scale)
        frame = resize(screen(self.renderers[mode], self.gen, self.count), cw, ch)
        self.photo = tk.PhotoImage(data=b"P6 %d %d 255\n" % (cw, ch) + frame.tobytes(), format="PPM")
        shake = (0, -4, 0, 4)[self.sent % 4]  # 살짝 흔들어 수신기가 새 화면을 구분하게 한다
        self.canvas.delete("all")
        self.canvas.create_image(w // 2 + shake, h // 2 + shake, image=self.photo)
        self.sent += 1
        if self.sent > 10:  # 느린 PC에서는 고른 초당 화면에 못 미치므로 실제 속도로 어림한다
            rate_now = min(rate, self.sent / (started - self.began))
        else:
            rate_now = rate
        self.status.set(f"{self.label} · 화면 {self.sent} / 최소 {self.need}"
                        f" (최소 약 {max(1, round(self.need / rate_now))}초) · {cw}x{ch}")
        self.progress.set(min(1, self.sent / self.need))
        self.job = self.after(max(1, int(1000 / rate - (time.perf_counter() - started) * 1000)), self._tick)


def run(initial: str | None):
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000003)  # 전송 중 절전 방지
    ctk.set_appearance_mode("System")
    app = App()
    if initial:
        app.after(300, app.send_file, Path(initial))
    app.mainloop()
