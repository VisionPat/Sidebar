#2026-02-19 Patrik Roth

"""
sidebar.py – Windows 11 Style Sidebar
======================================
Zeigt alle geöffneten Taskleisten-Fenster mit Icon und Titel.
Öffnet/Schließt sich per Hotkey (Win+S) oder Tray-Icon-Klick.

Abhängigkeiten:
    pip install pywin32 Pillow pystray
"""

import threading
import tkinter as tk
from tkinter import font as tkfont
import ctypes
import ctypes.wintypes
import sys
import time

try:
    import win32gui
    import win32con
    import win32api
    import win32process
    HAS_WIN32 = True
except ImportError:
    HAS_WIN32 = False

try:
    from PIL import Image, ImageTk, ImageDraw
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

try:
    import pystray
    HAS_PYSTRAY = True
except ImportError:
    HAS_PYSTRAY = False


# ─────────────────────────────────────────────
#  Hilfsfunktionen – Fenster & Icons sammeln
# ─────────────────────────────────────────────

def is_taskbar_window(hwnd: int) -> bool:
    """Prüft, ob ein Fenster in der Taskleiste angezeigt wird."""
    if not win32gui.IsWindowVisible(hwnd):
        return False
    title = win32gui.GetWindowText(hwnd)
    if not title:
        return False
    # Fenster ohne WS_EX_APPWINDOW und mit WS_EX_TOOLWINDOW ausschließen
    ex_style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
    if ex_style & win32con.WS_EX_TOOLWINDOW:
        return False
    # Eigenes Fenster ausschließen
    return True


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize",          ctypes.c_uint32),
        ("biWidth",         ctypes.c_int32),
        ("biHeight",        ctypes.c_int32),
        ("biPlanes",        ctypes.c_uint16),
        ("biBitCount",      ctypes.c_uint16),
        ("biCompression",   ctypes.c_uint32),
        ("biSizeImage",     ctypes.c_uint32),
        ("biXPelsPerMeter", ctypes.c_int32),
        ("biYPelsPerMeter", ctypes.c_int32),
        ("biClrUsed",       ctypes.c_uint32),
        ("biClrImportant",  ctypes.c_uint32),
    ]


def _hicon_to_bgra(hicon: int, size: int) -> "bytes | None":
    """Rendert ein HICON in einen BGRA-Puffer (rein ctypes, kein win32ui)."""
    gdi32  = ctypes.windll.gdi32
    user32 = ctypes.windll.user32

    screen_dc = user32.GetDC(0)
    mem_dc    = gdi32.CreateCompatibleDC(screen_dc)
    if not mem_dc:
        user32.ReleaseDC(0, screen_dc)
        return None
    bmp = gdi32.CreateCompatibleBitmap(screen_dc, size, size)
    if not bmp:
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, screen_dc)
        return None
    gdi32.SelectObject(mem_dc, bmp)

    # Hintergrund schwarz füllen
    black_brush = gdi32.GetStockObject(4)   # BLACK_BRUSH
    rect = ctypes.wintypes.RECT(0, 0, size, size)
    user32.FillRect(mem_dc, ctypes.byref(rect), black_brush)

    # Icon zeichnen (DI_NORMAL = 3)
    user32.DrawIconEx(mem_dc, 0, 0, hicon, size, size, 0, 0, 3)

    # Pixel auslesen
    bih = _BITMAPINFOHEADER()
    bih.biSize        = ctypes.sizeof(_BITMAPINFOHEADER)
    bih.biWidth       = size
    bih.biHeight      = -size   # top-down
    bih.biPlanes      = 1
    bih.biBitCount    = 32
    bih.biCompression = 0       # BI_RGB

    buf = (ctypes.c_byte * (size * size * 4))()
    gdi32.GetDIBits(mem_dc, bmp, 0, size, buf, ctypes.byref(bih), 0)

    gdi32.DeleteObject(bmp)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(0, screen_dc)
    return bytes(buf)


def get_window_icon(hwnd: int, size: int = 24) -> "tk.PhotoImage | None":
    """
    Extrahiert das Fenster-Icon als tk.PhotoImage.
    Funktioniert mit und ohne Pillow.
    """
    if not HAS_WIN32:
        return None
    try:
        # Icon-Handle ermitteln – mehrere Fallbacks
        WM_GETICON   = 0x007F
        ICON_SMALL   = 0
        ICON_BIG     = 1
        ICON_SMALL2  = 2
        GCLP_HICON   = -14

        user32 = ctypes.windll.user32
        hicon = user32.SendMessageW(hwnd, WM_GETICON, ICON_BIG,   0)
        if not hicon:
            hicon = user32.SendMessageW(hwnd, WM_GETICON, ICON_SMALL2, 0)
        if not hicon:
            hicon = user32.SendMessageW(hwnd, WM_GETICON, ICON_SMALL,  0)
        if not hicon:
            # GetClassLongPtr (64-bit-sicher)
            hicon = ctypes.windll.user32.GetClassLongPtrW(hwnd, GCLP_HICON)
        if not hicon:
            return None

        raw = _hicon_to_bgra(hicon, size)
        if not raw:
            return None

        # ── Pfad 1: mit Pillow ──────────────────
        if HAS_PIL:
            img = Image.frombytes("RGBA", (size, size), raw, "raw", "BGRA")
            return ImageTk.PhotoImage(img)

        # ── Pfad 2: ohne Pillow – PPM via base64 ─
        import base64
        # PPM Header (P6 = binary RGB)
        header = f"P6\n{size} {size}\n255\n".encode()
        # BGRA → RGB (jedes 4. Byte = Alpha weglassen)
        rgb = bytearray(size * size * 3)
        for i in range(size * size):
            b = raw[i * 4 + 0]
            g = raw[i * 4 + 1]
            r = raw[i * 4 + 2]
            rgb[i * 3 + 0] = r
            rgb[i * 3 + 1] = g
            rgb[i * 3 + 2] = b
        encoded = base64.b64encode(header + bytes(rgb)).decode()
        return tk.PhotoImage(data=encoded)

    except Exception:
        return None


def _get_process_name(hwnd: int) -> str:
    """Liefert den Prozessnamen (exe) eines Fensters für die Gruppierung."""
    try:
        pid = ctypes.wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        PROCESS_QUERY_LIMITED = 0x1000
        h = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED, False, pid.value)
        if not h:
            return ""
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.psapi.GetProcessImageFileNameW(h, buf, 260)
        ctypes.windll.kernel32.CloseHandle(h)
        return buf.value.split("\\")[-1].lower()
    except Exception:
        return ""


def get_open_windows():
    """
    Gibt Liste von (hwnd, title, icon_image) zurück.
    Gleiche Prozesse werden zusammengefasst (stabile Reihenfolge).
    """
    if not HAS_WIN32:
        return [(i, f"Demo-Fenster {i+1}", None) for i in range(6)]

    raw = []
    def _cb(hwnd, _):
        if is_taskbar_window(hwnd):
            title = win32gui.GetWindowText(hwnd)
            proc  = _get_process_name(hwnd)
            icon  = get_window_icon(hwnd, 16)
            raw.append((hwnd, title, icon, proc))
    win32gui.EnumWindows(_cb, None)

    # Stabile Sortierung: Reihenfolge des ersten Auftretens je Prozess beibehalten,
    # gleiche Prozesse direkt hintereinander
    seen_order = {}   # proc -> first index
    for i, (_, _, _, proc) in enumerate(raw):
        if proc not in seen_order:
            seen_order[proc] = i

    # Original-Index vor dem Sortieren festhalten (raw.index() wäre nach Sort ungültig)
    indexed = [(i, entry) for i, entry in enumerate(raw)]
    indexed.sort(key=lambda t: (seen_order[t[1][3]], t[0]))
    raw = [entry for _, entry in indexed]
    return [(hwnd, title, icon) for hwnd, title, icon, _ in raw]


def bring_window_to_front(hwnd: int):
    """Bringt ein Fenster in den Vordergrund."""
    if not HAS_WIN32:
        return
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass


# ─────────────────────────────────────────────
#  Sidebar-Widget
# ─────────────────────────────────────────────

BG_COLOR      = "#1c1c1e"        # Dunkel wie Win11 Flyouts
CARD_COLOR    = "#2c2c2e"
CARD_HOVER    = "#3a3a3c"
ACCENT_COLOR  = "#0078d4"        # Win-Blau
TEXT_PRIMARY  = "#f5f5f5"
TEXT_SECONDARY= "#a0a0a0"
SIDEBAR_WIDTH = 320
SIDEBAR_PAD   = 12
ANIM_STEPS    = 18
ANIM_DELAY    = 8               # ms


class Sidebar:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Win11 Sidebar")
        self.root.overrideredirect(True)       # kein Fensterrahmen
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.97)
        self.root.configure(bg=BG_COLOR)

        # Position berechnen
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        self.screen_w = sw
        self.screen_h = sh
        self.sidebar_h = sh - 48            # Platz für Taskleiste
        self.open_x  = sw - SIDEBAR_WIDTH  # sichtbare X-Position
        self.close_x = sw                  # versteckte X-Position

        self.is_open = False
        self.animating = False

        # Fenster initial versteckt (rechts off-screen)
        self.root.geometry(f"{SIDEBAR_WIDTH}x{self.sidebar_h}+{self.close_x}+0")

        self._build_ui()
        self._setup_hotkey()

        # Periodisch Fensterliste aktualisieren
        self._schedule_refresh()

        # Klick außerhalb → schließen (via globalem Mouse-Hook)
        self._start_mouse_hook()

    # ── UI aufbauen ──────────────────────────

    def _build_ui(self):
        # Header
        header = tk.Frame(self.root, bg=BG_COLOR)
        header.pack(fill="x", padx=SIDEBAR_PAD, pady=(14, 6))

        try:
            title_font = tkfont.Font(family="Segoe UI Variable Display", size=14, weight="bold")
            sub_font   = tkfont.Font(family="Segoe UI Variable Text", size=9)
            item_font  = tkfont.Font(family="Segoe UI Variable Text", size=10)
        except Exception:
            title_font = tkfont.Font(family="Segoe UI", size=14, weight="bold")
            sub_font   = tkfont.Font(family="Segoe UI", size=9)
            item_font  = tkfont.Font(family="Segoe UI", size=10)

        self._item_font = item_font

        tk.Label(header, text="Geöffnete Fenster", font=title_font,
                 bg=BG_COLOR, fg=TEXT_PRIMARY).pack(side="left")

        # Schließen-Button
        close_btn = tk.Label(header, text="✕", font=sub_font,
                             bg=BG_COLOR, fg=TEXT_SECONDARY, cursor="hand2")
        close_btn.pack(side="right", padx=4)
        close_btn.bind("<Button-1>", lambda e: self.toggle())

        # Trennlinie
        sep = tk.Frame(self.root, bg="#3a3a3c", height=1)
        sep.pack(fill="x", padx=SIDEBAR_PAD, pady=(0, 8))

        # Scrollbarer Bereich
        container = tk.Frame(self.root, bg=BG_COLOR)
        container.pack(fill="both", expand=True)

        canvas = tk.Canvas(container, bg=BG_COLOR, highlightthickness=0, bd=0)
        scrollbar = tk.Scrollbar(container, orient="vertical", command=canvas.yview,
                                  bg=BG_COLOR, troughcolor=BG_COLOR,
                                  activebackground=ACCENT_COLOR)
        canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        self._frame = tk.Frame(canvas, bg=BG_COLOR)
        self._canvas_window = canvas.create_window((0, 0), window=self._frame, anchor="nw")

        self._frame.bind("<Configure>",
            lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
            lambda e: canvas.itemconfig(self._canvas_window, width=e.width))

        # Mausrad scrollen
        canvas.bind("<MouseWheel>",
            lambda e: canvas.yview_scroll(-1 * (e.delta // 120), "units"))

        self._canvas = canvas
        self._scrollbar = scrollbar

        # Footer
        footer = tk.Frame(self.root, bg="#111113")
        footer.pack(fill="x", side="bottom")
        tk.Label(footer,
                 text="Win+Y  •  Klick um Fenster zu aktivieren",
                 font=sub_font, bg="#111113", fg=TEXT_SECONDARY,
                 pady=8).pack()

        self._refresh_window_list()

    def _refresh_window_list(self):
        """Lädt die Fensterliste neu und baut die Karten."""
        for w in self._frame.winfo_children():
            w.destroy()

        windows = get_open_windows()
        self._photo_refs = []          # GC-Schutz

        for hwnd, title, icon_img in windows:
            self._add_window_card(hwnd, title, icon_img)

        if not windows:
            tk.Label(self._frame, text="Keine Fenster geöffnet",
                     bg=BG_COLOR, fg=TEXT_SECONDARY,
                     font=self._item_font, pady=20).pack()

    def _add_window_card(self, hwnd, title, icon_img):
        pad = SIDEBAR_PAD

        card = tk.Frame(self._frame, bg=CARD_COLOR,
                        cursor="hand2", pady=2, padx=8)
        card.pack(fill="x", padx=pad, pady=2)

        # Icon – get_window_icon liefert direkt ein tk.PhotoImage (oder None)
        if icon_img:
            try:
                self._photo_refs.append(icon_img)
                icon_lbl = tk.Label(card, image=icon_img, bg=CARD_COLOR)
                icon_lbl.pack(side="left", padx=(0, 6))
            except Exception:
                self._fallback_icon(card)
        else:
            self._fallback_icon(card)

        # Titel (abschneiden wenn zu lang)
        short = title if len(title) <= 30 else title[:28] + "…"
        text_lbl = tk.Label(card, text=short, font=self._item_font,
                             bg=CARD_COLOR, fg=TEXT_PRIMARY,
                             anchor="w", justify="left")
        text_lbl.pack(side="left", fill="x", expand=True)

        # Hover-Effekt
        def on_enter(e, f=card):
            f.configure(bg=CARD_HOVER)
            for child in f.winfo_children():
                child.configure(bg=CARD_HOVER)

        def on_leave(e, f=card):
            f.configure(bg=CARD_COLOR)
            for child in f.winfo_children():
                child.configure(bg=CARD_COLOR)

        def on_click(e, h=hwnd):
            bring_window_to_front(h)
            self.toggle()

        for widget in [card, text_lbl]:
            widget.bind("<Enter>", on_enter)
            widget.bind("<Leave>", on_leave)
            widget.bind("<Button-1>", on_click)

    def _fallback_icon(self, parent):
        """Einfaches Platzhalter-Icon."""
        c = tk.Canvas(parent, width=16, height=16, bg=CARD_COLOR,
                      highlightthickness=0)
        c.pack(side="left", padx=(0, 8))
        c.create_rectangle(2, 2, 14, 14, fill="#444", outline="#666")
        c.create_text(8, 8, text="□", fill=TEXT_SECONDARY, font=("Segoe UI", 7))

    # ── Animation ───────────────────────────

    def toggle(self):
        if self.animating:
            return
        if self.is_open:
            self._animate_close()
        else:
            self._refresh_window_list()
            self._animate_open()

    def _animate_open(self):
        self.animating = True
        self.is_open   = True
        start = self.close_x
        end   = self.open_x
        step  = (start - end) / ANIM_STEPS

        def _step(x):
            x = max(end, x - step)
            self.root.geometry(f"{SIDEBAR_WIDTH}x{self.sidebar_h}+{int(x)}+0")
            self.root.deiconify()
            if x > end:
                self.root.after(ANIM_DELAY, lambda: _step(x))
            else:
                self.animating = False
                self.root.focus_force()

        _step(float(start))

    def _animate_close(self):
        self.animating = True
        self.is_open   = False
        start = self.open_x
        end   = self.close_x
        step  = (end - start) / ANIM_STEPS

        def _step(x):
            x = min(end, x + step)
            self.root.geometry(f"{SIDEBAR_WIDTH}x{self.sidebar_h}+{int(x)}+0")
            if x < end:
                self.root.after(ANIM_DELAY, lambda: _step(x))
            else:
                self.root.withdraw()
                self.animating = False

        _step(float(start))

    def _start_mouse_hook(self):
        """Globaler Mouse-Hook: Klick außerhalb der Sidebar → schließen."""
        WH_MOUSE_LL   = 14
        WM_LBUTTONDOWN = 0x0201
        WM_RBUTTONDOWN = 0x0204

        HOOKPROC = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_int, ctypes.wintypes.WPARAM, ctypes.c_void_p)

        class MSLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [("pt",      ctypes.wintypes.POINT),
                        ("mouseData", ctypes.wintypes.DWORD),
                        ("flags",     ctypes.wintypes.DWORD),
                        ("time",      ctypes.wintypes.DWORD),
                        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

        _next_mouse = ctypes.windll.user32.CallNextHookEx
        _next_mouse.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                 ctypes.wintypes.WPARAM, ctypes.c_void_p]
        _next_mouse.restype  = ctypes.c_long

        def mouse_handler(nCode, wParam, lParam):
            if nCode >= 0 and wParam in (WM_LBUTTONDOWN, WM_RBUTTONDOWN):
                if self.is_open:
                    ms = ctypes.cast(lParam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                    cx, cy = ms.pt.x, ms.pt.y
                    # Sidebar-Bereich prüfen
                    sx = self.open_x
                    sy = 0
                    sw = SIDEBAR_WIDTH
                    sh = self.sidebar_h
                    inside = (sx <= cx <= sx + sw) and (sy <= cy <= sy + sh)
                    if not inside:
                        self.root.after(0, self._animate_close)
            return _next_mouse(None, nCode, wParam, lParam)

        self._mouse_hook_cb = HOOKPROC(mouse_handler)

        def _run():
            hook = ctypes.windll.user32.SetWindowsHookExW(
                WH_MOUSE_LL, self._mouse_hook_cb, None, 0)
            msg = ctypes.wintypes.MSG()
            while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
                ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
                ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))
            ctypes.windll.user32.UnhookWindowsHookEx(hook)

        threading.Thread(target=_run, daemon=True).start()

    def _close_if_open(self):
        if self.is_open:
            self.root.after(100, lambda: self._animate_close()
                            if self.is_open else None)

    # ── Hotkey (Win+Y) via Low-Level Hook ───

    def _setup_hotkey(self):
        """Low-Level Keyboard Hook für Win+Y (umgeht Windows-Reservierungen)."""
        threading.Thread(target=self._hook_thread, daemon=True).start()

    def _hook_thread(self):
        """Läuft in eigenem Thread mit eigenem Message-Loop."""
        VK_Y          = 0x59
        VK_LWIN       = 0x5B
        VK_RWIN       = 0x5C
        WH_KEYBOARD_LL = 13
        WM_KEYDOWN     = 0x0100
        WM_SYSKEYDOWN  = 0x0104

        win_pressed    = [False]
        other_pressed  = [False]   # wurde nach Win-Down noch eine andere Taste gedrückt?

        # 64-bit-sicher: lParam als c_void_p (Pointer-Breite), nicht LPARAM
        HOOKPROC = ctypes.WINFUNCTYPE(
            ctypes.c_long,
            ctypes.c_int,
            ctypes.wintypes.WPARAM,
            ctypes.c_void_p,
        )

        class KBDLLHOOKSTRUCT(ctypes.Structure):
            _fields_ = [
                ("vkCode",      ctypes.wintypes.DWORD),
                ("scanCode",    ctypes.wintypes.DWORD),
                ("flags",       ctypes.wintypes.DWORD),
                ("time",        ctypes.wintypes.DWORD),
                ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong)),
            ]

        # CallNextHookEx explizit mit void* für lParam deklarieren
        _next = ctypes.windll.user32.CallNextHookEx
        _next.argtypes = [ctypes.c_void_p, ctypes.c_int,
                          ctypes.wintypes.WPARAM, ctypes.c_void_p]
        _next.restype  = ctypes.c_long

        def low_level_handler(nCode, wParam, lParam):
            if nCode >= 0:
                kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                vk = kb.vkCode

                if wParam in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    if vk in (VK_LWIN, VK_RWIN):
                        win_pressed[0]   = True
                        other_pressed[0] = False   # Reset bei neuem Win-Druck
                    elif vk == VK_Y and win_pressed[0]:
                        other_pressed[0] = True
                        self.root.after(0, self.toggle)
                        return 1   # Taste schlucken
                    elif win_pressed[0]:
                        other_pressed[0] = True    # andere Kombi → kein Solo-Win
                else:              # KEYUP
                    if vk in (VK_LWIN, VK_RWIN):
                        if win_pressed[0] and not other_pressed[0]:
                            # Win solo losgelassen → Sidebar schließen
                            if self.is_open:
                                self.root.after(0, self._animate_close)
                        win_pressed[0] = False

            return _next(None, nCode, wParam, lParam)

        self._hook_cb = HOOKPROC(low_level_handler)   # GC-Schutz
        hook = ctypes.windll.user32.SetWindowsHookExW(
            WH_KEYBOARD_LL, self._hook_cb, None, 0
        )

        msg = ctypes.wintypes.MSG()
        while ctypes.windll.user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            ctypes.windll.user32.TranslateMessage(ctypes.byref(msg))
            ctypes.windll.user32.DispatchMessageW(ctypes.byref(msg))

        ctypes.windll.user32.UnhookWindowsHookEx(hook)

    # ── Taskleisten-Erkennung ────────────────

    def _start_taskbar_watcher(self):
        """
        Hintergrund-Thread: überwacht ob die Auto-Hide-Taskleiste ein- oder
        ausblendet, indem das Fenster-Rect von Shell_TrayWnd geprüft wird.
        Im versteckten Zustand ragt die Taskleiste fast vollständig außerhalb
        des Bildschirms (nur ~2px sichtbar). Beim Einblenden springt das Rect
        in den sichtbaren Bereich.
        """
        user32 = ctypes.windll.user32

        # Shell_TrayWnd-Handle einmalig holen
        taskbar_hwnd = user32.FindWindowW("Shell_TrayWnd", None)

        class RECT(ctypes.Structure):
            _fields_ = [("left",   ctypes.c_long), ("top",    ctypes.c_long),
                        ("right",  ctypes.c_long), ("bottom", ctypes.c_long)]

        _was_visible = False

        def _is_taskbar_visible(hwnd):
            """True wenn Taskleiste im sichtbaren Bereich liegt."""
            if not hwnd:
                return False
            r = RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(r))
            sh = self.screen_h
            sw = self.screen_w
            # Sichtbar wenn ein bedeutender Teil innerhalb des Bildschirms liegt
            visible_h = min(r.bottom, sh) - max(r.top, 0)
            visible_w = min(r.right,  sw) - max(r.left, 0)
            bar_h = r.bottom - r.top
            bar_w = r.right  - r.left
            if bar_h > 0 and bar_w > 0:
                ratio = (visible_h * visible_w) / (bar_h * bar_w)
                return ratio > 0.5   # >50% sichtbar = eingeblendet
            return False

        def _watch():
            nonlocal taskbar_hwnd, _was_visible
            while True:
                # Handle neu holen falls Taskleiste neu gestartet wurde
                if not taskbar_hwnd:
                    taskbar_hwnd = user32.FindWindowW("Shell_TrayWnd", None)

                visible = _is_taskbar_visible(taskbar_hwnd)

                if visible and not _was_visible:
                    # Taskleiste gerade eingeblendet
                    if not self.is_open:
                        self.root.after(0, self.toggle)
                # Taskleiste ausgeblendet → Sidebar bleibt offen

                _was_visible = visible
                time.sleep(0.1)

        threading.Thread(target=_watch, daemon=True).start()

    # ── Auto-Refresh ────────────────────────

    def _schedule_refresh(self):
        """Aktualisiert die Liste alle 3 s wenn geöffnet."""
        if self.is_open:
            self._refresh_window_list()
        self.root.after(3000, self._schedule_refresh)

    # ── Systemtray ──────────────────────────

    def _run_tray(self):
        if not (HAS_PYSTRAY and HAS_PIL):
            return

        # Einfaches Tray-Icon erzeugen
        img = Image.new("RGB", (64, 64), color=ACCENT_COLOR)
        d   = ImageDraw.Draw(img)
        d.rectangle([16, 14, 48, 50], fill="white")
        d.rectangle([20, 22, 30, 28], fill=ACCENT_COLOR)
        d.rectangle([34, 22, 44, 28], fill=ACCENT_COLOR)
        d.rectangle([20, 36, 44, 42], fill=ACCENT_COLOR)

        icon = pystray.Icon(
            "Win11Sidebar",
            img,
            "Win11 Sidebar",
            menu=pystray.Menu(
                pystray.MenuItem("Sidebar öffnen/schließen",
                                  lambda: self.root.after(0, self.toggle)),
                pystray.MenuItem("Beenden",
                                  lambda: (icon.stop(),
                                           self.root.after(0, self.root.destroy)))
            )
        )
        icon.run()

    def run(self):
        # Tray-Icon in eigenem Thread
        if HAS_PYSTRAY and HAS_PIL:
            threading.Thread(target=self._run_tray, daemon=True).start()

        # Taskleisten-Watcher starten
        self._start_taskbar_watcher()

        print("Win11 Sidebar gestartet.")
        print("  • Hotkey : Win+Y  (öffnen/schließen)")
        if HAS_PYSTRAY:
            print("  • Tray   : Systemtray-Icon aktiv")
        if not HAS_WIN32:
            print("  ⚠  pywin32 nicht gefunden – Demo-Modus aktiv")
        if not HAS_PIL:
            print("  ⚠  Pillow nicht gefunden – keine Icons")

        self.root.mainloop()


# ─────────────────────────────────────────────

if __name__ == "__main__":
    # DPI-Awareness für scharfe Darstellung auf HiDPI
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

    sidebar = Sidebar()
    sidebar.run()
