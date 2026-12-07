# -*- coding: utf-8 -*-
"""
Phone Agent - desktop GUI that lets an AI agent control an Android phone over adb.

Run:  pythonw app.pyw
"""

import io
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

import phone  # local module: adb bridge (phone.py)

APP_DIR = os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else __file__))
WORKSPACE = os.path.join(APP_DIR, "workspace")
os.makedirs(WORKSPACE, exist_ok=True)
CONFIG_PATH = os.path.join(APP_DIR, "config.json")
HISTORY_PATH = os.path.join(WORKSPACE, "history.json")
PHONE_PY = os.path.join(APP_DIR, "phone.py")

TITLE = "Phone Agent"
VERSION = "1.2"

# ------------------------------------------------------------------ appearance

def _read_cfg_early():
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


PALETTES = {
    "dark": {
        "bg": "#0f1115", "card": "#171a21", "card2": "#1e222b", "line": "#2a3040",
        "text": "#e8eaf0", "mut": "#8790a3", "sel": "#2b3550", "hint": "#5d6476",
    },
    "gray": {
        "bg": "#2b2f36", "card": "#353a43", "card2": "#3f4550", "line": "#4a515d",
        "text": "#eef1f6", "mut": "#a8b0bd", "sel": "#55607a", "hint": "#98a0ad",
    },
    "light": {
        "bg": "#f1f3f7", "card": "#ffffff", "card2": "#e7eaf0", "line": "#cfd5df",
        "text": "#141821", "mut": "#5f6878", "sel": "#c7d7f5", "hint": "#7a8496",
    },
}

THEME = str(_read_cfg_early().get("theme") or "dark")
if THEME not in PALETTES:
    THEME = "dark"
_P = PALETTES[THEME]

BG = _P["bg"]
CARD = _P["card"]
CARD2 = _P["card2"]
LINE = _P["line"]
TEXT = _P["text"]
MUT = _P["mut"]
SEL = _P["sel"]
HINT = _P["hint"]
GREEN = "#22c55e"
BLUE = "#3b82f6" if THEME != "light" else "#2563eb"
RED = "#f87171" if THEME != "light" else "#dc2626"
YELLOW = "#fbbf24" if THEME != "light" else "#b45309"

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

DEFAULT_PROMPT_HEAD = """Задача пользователя ниже. Работай по своим правилам и инструментам phone_*.

"""


def find_python():
    cands = [
        os.environ.get("PHONEAGENT_PYTHON"),
        shutil.which("python"),
        shutil.which("python3"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Python\Python313\python.exe"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\Python\Python312\python.exe"),
    ]
    if not getattr(sys, "frozen", False):
        cands.append(sys.executable)
    for c in cands:
        if c and os.path.isfile(c) and "WindowsApps" not in c:
            return c
    return None


def write_mcp_config(py):
    cfg = {
        "$schema": "https://opencode.ai/config.json",
        "mcp": {
            "servers": {
                "phone": {
                    "type": "local",
                    "command": [py, os.path.join(APP_DIR, "phone_mcp.py")],
                    "codemode": False,
                    "protocol": "legacy",
                    "timeout": {"startup": 30000, "execution": 300000},
                }
            }
        },
    }
    try:
        if os.environ.get("PHONEAGENT_PHONE_PY"):
            cfg["mcp"]["servers"]["phone"]["environment"] = {
                "PHONEAGENT_PHONE_PY": os.environ["PHONEAGENT_PHONE_PY"]}
        with open(os.path.join(WORKSPACE, "opencode.json"), "w",
                  encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def sync_agent_file():
    """Копирует описание агента phone в workspace/.opencode/agents/phone.md."""
    src = os.path.join(APP_DIR, "phone_agent.md")
    dst = os.path.join(WORKSPACE, ".opencode", "agents", "phone.md")
    try:
        if os.path.isfile(src):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(src, "r", encoding="utf-8") as f:
                text = f.read()
            with open(dst, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
    except OSError:
        pass


# ------------------------------------------------------------------- utilities

def load_config():
    cfg = {"model": "opencode/big-pickle", "live_screen": True,
           "opencode": "", "adb": "", "theme": "dark", "geometry": ""}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    return cfg


def load_history():
    try:
        with open(HISTORY_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        return list(data.get("conversations") or [])
    except (OSError, ValueError):
        return []


def save_history(conversations):
    try:
        with open(HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump({"conversations": conversations[:80]}, f, ensure_ascii=False)
    except OSError:
        pass


def opencode_models(oc):
    """Список моделей OpenCode для выпадающего списка в настройках."""
    if not oc:
        return []
    try:
        p = subprocess.run([oc, "models"], capture_output=True, timeout=60,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000)
    except Exception:  # noqa: BLE001
        return []
    out = ANSI_RE.sub("", p.stdout.decode("utf-8", "replace"))
    items = []
    for line in out.splitlines():
        line = line.strip()
        if "/" in line and " " not in line and len(line) < 120:
            items.append(line)
    return sorted(set(items))


def restart_app(root):
    """Перезапуск приложения (нужен после смены темы)."""
    log("restart for theme")
    try:
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable], cwd=APP_DIR, close_fds=True)
        else:
            subprocess.Popen([sys.executable, os.path.abspath(__file__)],
                             cwd=APP_DIR, close_fds=True)
    except Exception as e:  # noqa: BLE001
        log("restart failed: %r" % e)
    try:
        root.destroy()
    except tk.TclError:
        pass


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except OSError:
        pass


def log(msg):
    try:
        with open(os.path.join(WORKSPACE, "app.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(msg) + "\n")
    except OSError:
        pass


def keep_awake_async(py):
    def go():
        try:
            subprocess.run([py, PHONE_PY, "keepawake"], capture_output=True,
                           timeout=20, creationflags=0x08000000)
        except Exception:  # noqa: BLE001
            pass
    threading.Thread(target=go, daemon=True).start()


def find_opencode():
    cands = [
        os.environ.get("PHONEAGENT_OPENCODE"),
        os.path.expandvars(r"%APPDATA%\npm\node_modules\@opencode\cli\bin\opencode.exe"),
        shutil.which("opencode.exe"),
        shutil.which("opencode"),
        shutil.which("opencode.cmd"),
        os.path.expandvars(r"%LOCALAPPDATA%\Programs\opencode\opencode.exe"),
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def adb_devices():
    adb = phone.ADB
    if not adb:
        return {"ok": False, "state": "noadb", "error": "adb не найден"}
    try:
        p = subprocess.run([adb, "devices", "-l"], capture_output=True, timeout=15,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "state": "error", "error": str(e)}
    out = p.stdout.decode("utf-8", "replace")
    rows = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        extra = dict(x.split(":", 1) for x in parts[2:] if ":" in x)
        rows.append({"serial": parts[0],
                     "state": parts[1] if len(parts) > 1 else "?",
                     "model": extra.get("model", "")})
    ready = [r for r in rows if r["state"] == "device"]
    if ready:
        return {"ok": True, "state": "device", "serial": ready[0]["serial"],
                "model": ready[0]["model"], "all": rows}
    if rows:
        return {"ok": False, "state": rows[0]["state"],
                "serial": rows[0]["serial"], "model": rows[0].get("model", ""), "all": rows}
    return {"ok": False, "state": "none", "error": "нет устройств", "all": rows}


def adb_frame(serial, timeout=20):
    """Быстрый снимок экрана: raw RGBA (в ~1.5 раза быстрее PNG)."""
    adb = phone.ADB
    if not adb:
        return None
    try:
        p = subprocess.run([adb, "-s", serial, "exec-out", "screencap"],
                           capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000)
        data = p.stdout
        if len(data) > 12:
            w, h, fmt = struct.unpack("<III", data[:12])
            need = w * h * 4
            if (0 < w <= 10000 and 0 < h <= 10000 and fmt in (1, 2)
                    and len(data) >= 12 + need):
                im = Image.frombuffer("RGBA", (w, h), data[12:12 + need],
                                      "raw", "RGBA", 0, 1)
                return im.copy()
    except Exception:  # noqa: BLE001
        pass
    # запасной путь — обычный PNG
    try:
        p = subprocess.run([adb, "-s", serial, "exec-out", "screencap", "-p"],
                           capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL, creationflags=0x08000000)
        if p.stdout.startswith(b"\x89PNG"):
            return Image.open(io.BytesIO(p.stdout))
    except Exception:  # noqa: BLE001
        pass
    return None


def adb_cmd(serial, args, timeout=15):
    """Вернуть (код возврата, текст stdout+stderr) одной команды adb."""
    adb = phone.ADB
    if not adb:
        return 1, "adb не найден"
    try:
        p = subprocess.run([adb, "-s", serial] + args, capture_output=True,
                           timeout=timeout, stdin=subprocess.DEVNULL,
                           creationflags=0x08000000)
        return p.returncode, (p.stdout + p.stderr).decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


# ------------------------------------------------------------------------- GUI

class App:
    def __init__(self, root):
        self.root = root
        self.cfg = load_config()
        self.q = queue.Queue()
        self.proc = None
        self.busy = False
        self.device = None
        self.live = bool(self.cfg.get("live_screen", True))
        self.history = []          # [(role, text)]
        self.stop_flag = threading.Event()
        self.photo = None
        self.preview_w = 340
        self.last_frame_at = 0
        self.python = find_python()
        if self.python:
            write_mcp_config(self.python)
        sync_agent_file()
        self._seen_parts = set()
        self._ph = False
        self._run = None
        self._dialog_id = int(time.time() * 1000)
        self._models = []
        self._model_cb = None
        self.transcript = []       # [[kind, text]] - всё, что видно в чате
        self._last_im = None
        self._last_size = (0, 0)

        root.title(TITLE)
        root.configure(bg=BG)
        root.minsize(860, 480)
        sw = root.winfo_screenwidth()
        sh = root.winfo_screenheight()
        geom = (self.cfg.get("geometry") or "").strip()
        m = re.match(r"^(\d+)x(\d+)([+-]\d+)([+-]\d+)$", geom)
        if m:
            gw, gh = int(m.group(1)), int(m.group(2))
            gx, gy = int(m.group(3)), int(m.group(4))
            # окно должно целиком помещаться в рабочую область: иначе нижние
            # кнопки и поле ввода оказываются за краем экрана
            if not (gw >= 860 and gh >= 480
                    and gw <= sw - 40 and gh <= sh - 80
                    and -5 <= gx <= sw - gw - 20
                    and 0 <= gy <= max(0, sh - gh - 60)):
                geom = ""
        if not geom:
            w = max(900, min(1200, sw - 100))
            h = max(500, min(820, sh - 140))
            x = max(0, (sw - w) // 2)
            y = max(10, (sh - h) // 2)
            geom = "%dx%d+%d+%d" % (w, h, x, y)
        root.geometry(geom)
        try:
            root.iconbitmap(os.path.join(APP_DIR, "icon.ico"))
        except Exception:  # noqa: BLE001
            pass

        self._build()
        self._update_history_btn()
        self._poll_loop = threading.Thread(target=self._device_loop, daemon=True)
        self._poll_loop.start()
        self._frame_thread = threading.Thread(target=self._frame_loop, daemon=True)
        self._frame_thread.start()
        self._drain()

        self.append("sys", "Подключите телефон по USB и включите «Отладка по USB». "
                           "Затем напишите, что сделать, например: «открой настройки и включи Wi-Fi».")
        self.entry.focus_set()

    # ---------------------------------------------------------------- ui build
    def _build(self):
        head = tk.Frame(self.root, bg=BG)
        head.pack(fill="x", padx=22, pady=(16, 6))

        left = tk.Frame(head, bg=BG)
        left.pack(side="left")
        tk.Label(left, text="◉  " + TITLE, bg=BG, fg=TEXT,
                 font=("Segoe UI Semibold", 16)).pack(anchor="w")
        tk.Label(left, text="агент управляет Android-телефоном через adb",
                 bg=BG, fg=MUT, font=("Segoe UI", 9)).pack(anchor="w")

        right = tk.Frame(head, bg=BG)
        right.pack(side="right")
        self.status_frame = tk.Frame(right, bg=CARD, highlightthickness=1,
                                     highlightbackground=LINE)
        self.status_frame.pack(side="left", padx=(0, 10), ipady=2)
        self.status_dot = tk.Label(self.status_frame, text="●", bg=CARD, fg=RED,
                                   font=("Segoe UI", 12))
        self.status_dot.pack(side="left", padx=(10, 4))
        self.status_lbl = tk.Label(self.status_frame, text="поиск телефона…", bg=CARD,
                                   fg=MUT, font=("Segoe UI", 9))
        self.status_lbl.pack(side="left", padx=(0, 12))

        self.btn(right, "Помощь", self.show_help).pack(side="left")
        self.btn(right, "Настройки", self.show_settings).pack(side="left", padx=(8, 0))

        # ---- toolbar: всегда видна, даже если окно низкое
        bar = tk.Frame(self.root, bg=BG)
        bar.pack(fill="x", padx=22, pady=(8, 0))
        self.btn(bar, "⌂ Домой", lambda: self.quick("home"), small=True).pack(side="left")
        self.btn(bar, "← Назад", lambda: self.quick("back"), small=True).pack(side="left", padx=(6, 0))
        self.btn(bar, "Снимок", self.quick_shot, small=True).pack(side="left", padx=(6, 0))
        self.btn(bar, "Нажатия", self.fix_inject, small=True).pack(side="left", padx=(6, 0))
        self.live_var = tk.BooleanVar(value=self.live)
        tk.Checkbutton(bar, text="живой экран", variable=self.live_var, bg=BG,
                       fg=MUT, selectcolor=CARD2, activebackground=BG,
                       activeforeground=TEXT, font=("Segoe UI", 9),
                       command=self._toggle_live).pack(side="left", padx=(12, 0))
        tk.Label(bar, text="│", bg=BG, fg=LINE, font=("Segoe UI", 10)).pack(
            side="left", padx=10)
        self.btn(bar, "＋ Новый диалог", self.new_dialog, small=True).pack(side="left")
        self.hist_btn = self.btn(bar, "История", self.show_history, small=True)
        self.hist_btn.pack(side="left", padx=(6, 0))

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=22, pady=(6, 0))

        # ---- left: phone preview
        col = tk.Frame(body, bg=BG, width=372)
        col.pack(side="left", fill="y")
        col.pack_propagate(False)

        tk.Label(col, text="ЭКРАН ТЕЛЕФОНА", bg=BG, fg=MUT,
                 font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(0, 6))

        self.screen_card = tk.Frame(col, bg="#000000", highlightthickness=1,
                                    highlightbackground=LINE, width=360, height=560)
        self.screen_card.pack(fill="both", expand=True)
        self.screen_card.pack_propagate(False)
        self.preview = tk.Label(self.screen_card, bg="#000000", fg=MUT,
                                text="Телефон не подключён",
                                font=("Segoe UI", 10), justify="center")
        self.preview.place(relx=0.5, rely=0.5, anchor="center")
        self.screen_card.bind("<Configure>", lambda e: self._render_frame())

        # ---- right: chat
        chat = tk.Frame(body, bg=BG)
        chat.pack(side="left", fill="both", expand=True, padx=(18, 0))

        tk.Label(chat, text="ДИАЛОГ С АГЕНТОМ", bg=BG, fg=MUT,
                 font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(0, 6))

        # сначала снизу — поле ввода и кнопки, потом растягиваемый чат,
        # чтобы поле ввода никогда не «съедалось» краем экрана
        row = tk.Frame(chat, bg=BG)
        row.pack(side="bottom", fill="x", pady=(8, 0))

        inp = tk.Frame(chat, bg=BG)
        inp.pack(side="bottom", fill="x", pady=(8, 0))
        box = tk.Frame(inp, bg=CARD2, highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="x")
        self.entry = tk.Text(box, bg=CARD2, fg=TEXT, relief="flat", height=2,
                             font=("Segoe UI", 10), insertbackground=TEXT,
                             padx=12, pady=8, wrap="word",
                             highlightthickness=0)
        self.entry.pack(fill="x")
        self.entry.bind("<Return>", self._on_return)
        self.entry.bind("<Shift-Return>", lambda e: None)
        self._placeholder()
        self.entry.bind("<FocusIn>", self._focus_in)
        self.entry.bind("<FocusOut>", self._focus_out)

        wrap = tk.Frame(chat, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        wrap.pack(side="bottom", fill="both", expand=True)
        self.chat = tk.Text(wrap, bg=CARD, fg=TEXT, relief="flat", wrap="word",
                            font=("Segoe UI", 10), padx=16, pady=12,
                            insertbackground=TEXT, state="disabled",
                            selectbackground=SEL, spacing1=2, spacing3=6)
        sb = tk.Scrollbar(wrap, command=self.chat.yview, width=10, relief="flat",
                          bg=CARD2, troughcolor=CARD, bd=0, highlightthickness=0)
        self.chat.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.chat.pack(side="left", fill="both", expand=True)
        self.chat.tag_configure("user", foreground=BLUE, font=("Segoe UI Semibold", 10),
                                lmargin1=0, lmargin2=0, spacing1=8)
        self.chat.tag_configure("agent", foreground=TEXT, lmargin1=0, lmargin2=0)
        self.chat.tag_configure("tool", foreground=MUT, font=("Consolas", 8),
                                lmargin1=10, lmargin2=10)
        self.chat.tag_configure("err", foreground=RED)
        self.chat.tag_configure("sys", foreground=MUT, font=("Segoe UI", 9, "italic"),
                                lmargin1=0, lmargin2=0)

        self.send_btn = tk.Button(row, text="Отправить  ⏎", command=self.send,
                                  bg=GREEN, fg="#08130c", relief="flat", bd=0,
                                  font=("Segoe UI Semibold", 10), padx=18, pady=7,
                                  activebackground="#16a34a", cursor="hand2")
        self.send_btn.pack(side="left")
        self.stop_btn = tk.Button(row, text="Стоп", command=self.stop,
                                  bg=CARD2, fg=RED, relief="flat", bd=0,
                                  font=("Segoe UI", 10), padx=16, pady=7,
                                  activebackground=CARD2, cursor="hand2",
                                  state="disabled")
        self.stop_btn.pack(side="left", padx=(8, 0))
        self.hint = tk.Label(row, text="Enter — отправить · Shift+Enter — новая строка",
                             bg=BG, fg=HINT, font=("Segoe UI", 8))
        self.hint.pack(side="right")

        foot = tk.Frame(self.root, bg=BG)
        foot.pack(fill="x", padx=22, pady=(8, 10))
        self.foot_lbl = tk.Label(foot, text="", bg=BG, fg=HINT,
                                 font=("Segoe UI", 8))
        self.foot_lbl.pack(side="left")
        tk.Label(foot, text="v" + VERSION, bg=BG, fg=HINT,
                 font=("Segoe UI", 8)).pack(side="right")
        self._update_foot()

    def btn(self, parent, text, cmd, small=False):
        b = tk.Button(parent, text=text, command=cmd, bg=CARD, fg=TEXT, relief="flat",
                      bd=0, font=("Segoe UI", 9 if small else 10),
                      padx=12 if small else 14, pady=5 if small else 6,
                      activebackground=CARD2, activeforeground=TEXT, cursor="hand2",
                      highlightthickness=1, highlightbackground=LINE,
                      highlightcolor=LINE)
        return b

    def _update_foot(self):
        oc = find_opencode()
        self.foot_lbl.configure(
            text="модель: %s   ·   агент: %s   ·   adb: %s   ·   python: %s   ·   opencode: %s" % (
                self.cfg.get("model") or "по умолчанию",
                self.cfg.get("agent") or "phone",
                "ok" if phone.ADB else "не найден",
                "ok" if self.python else "не найден",
                "ok" if oc else "не найден"))

    # -------------------------------------------------------------- placeholders
    def _placeholder(self):
        self.entry.delete("1.0", "end")
        self.entry.insert("1.0", "Что сделать на телефоне?")
        self.entry.configure(fg=HINT)
        self._ph = True

    def _focus_in(self, _e):
        if getattr(self, "_ph", False):
            self.entry.delete("1.0", "end")
            self.entry.configure(fg=TEXT)
            self._ph = False

    def _focus_out(self, _e):
        if not self.entry.get("1.0", "end").strip():
            self._placeholder()

    # ------------------------------------------------------------------- chat
    def append(self, kind, text, tag=None):
        self.chat.configure(state="normal")
        prefix = {"user": "Вы  ", "agent": "", "tool": "", "err": "Ошибка: ",
                  "sys": ""}.get(kind, "")
        if kind == "agent":
            self.chat.insert("end", text + "\n\n", (tag or kind,))
        else:
            self.chat.insert("end", prefix + text + "\n", (tag or kind,))
        self.chat.configure(state="disabled")
        self.chat.see("end")
        try:
            self.transcript.append([kind, text])
        except AttributeError:
            pass

    def _on_return(self, e):
        if e.state & 0x0001:  # Shift
            return None
        self.send()
        return "break"

    # ------------------------------------------------------------------ device
    def _device_loop(self):
        while True:
            try:
                d = adb_devices()
            except Exception as e:  # noqa: BLE001
                d = {"ok": False, "state": "error", "error": str(e)}
            self.q.put(("dev", d))
            time.sleep(2.0)

    def _frame_loop(self):
        """Живой экран: отдельный поток, без лишних пауз."""
        fails = 0
        while True:
            d = self.device or {}
            if not self.live or not d.get("ok"):
                fails = 0
                time.sleep(0.5)
                continue
            im = adb_frame(d["serial"], timeout=25)
            if im:
                fails = 0
                self.q.put(("frame", im))
                time.sleep(0.08 if not self.busy else 1.6)
            else:
                fails += 1
                time.sleep(min(4.0, 0.4 * fails))

    def _toggle_live(self):
        self.live = bool(self.live_var.get())
        self.cfg["live_screen"] = self.live
        save_config(self.cfg)

    def _drain(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                try:
                    if kind == "dev":
                        self._on_device(payload)
                    elif kind == "frame":
                        self._on_frame(payload)
                    elif kind == "text":
                        self.append("agent", payload)
                    elif kind == "tool":
                        self.append("tool", payload)
                    elif kind == "err":
                        self.append("err", payload)
                    elif kind == "sys":
                        self.append("sys", payload)
                    elif kind == "models":
                        self._fill_models(payload)
                    elif kind == "done":
                        self._on_done(payload)
                except Exception as e:  # noqa: BLE001
                    log("drain error: %r" % e)
                    self.append("err", "внутренняя ошибка интерфейса: %s" % e)
        except queue.Empty:
            pass
        self.root.after(40, self._drain)

    def _on_device(self, d):
        prev = self.device
        self.device = d
        st = d.get("state")
        if d.get("ok"):
            model = d.get("model") or d.get("serial")
            self.status_dot.configure(fg=GREEN)
            self.status_lbl.configure(text="подключён: " + model, fg=TEXT)
            if not prev or not prev.get("ok"):
                self.append("sys", "Телефон на связи: %s (%s)" % (model, d.get("serial")))
            self.send_btn.configure(state="normal")
        else:
            self.status_dot.configure(fg=RED)
            msg = {"unauthorized": "телефон не разрешён — подтвердите отладку",
                   "offline": "устройство offline",
                   "noadb": "adb не найден",
                   "none": "телефон не подключён"}.get(st, st or "нет устройства")
            self.status_lbl.configure(text=msg, fg=YELLOW if st == "unauthorized" else MUT)
            self.send_btn.configure(state="disabled")
            if st == "unauthorized" and (not prev or prev.get("state") != "unauthorized"):
                self.append("sys", "На телефоне подтвердите «Разрешить отладку по USB».")
            if (self.busy and prev and prev.get("ok")
                    and st in ("none", "offline")
                    and not getattr(self, "_lost_warned", False)):
                self._lost_warned = True
                self.append("sys", "Телефон отключился от USB. Проверьте кабель и "
                                   "разблокируйте экран — задача может не завершиться.")
        if d.get("ok"):
            self._lost_warned = False

    def _on_frame(self, im):
        self.last_frame_at = time.time()
        if not getattr(self, "_frame_logged", False):
            self._frame_logged = True
            log("first frame %dx%d" % im.size)
        data = im.tobytes()
        if data == getattr(self, "_last_frame_bytes", None):
            return
        self._last_frame_bytes = data
        self._last_im = im
        self._render_frame(force=True)

    def _render_frame(self, force=False):
        im = getattr(self, "_last_im", None)
        if im is None:
            return
        w = max(120, self.screen_card.winfo_width() - 2)
        h = max(120, self.screen_card.winfo_height() - 2)
        size = (max(1, int(im.width * min(w / im.width, h / im.height))),
                max(1, int(im.height * min(w / im.width, h / im.height))))
        if not force and size == getattr(self, "_last_size", None):
            return
        self._last_size = size
        try:
            thumb = im.resize(size, Image.BILINEAR)
            self.photo = ImageTk.PhotoImage(thumb)
        except Exception as e:  # noqa: BLE001
            log("frame render failed: %r" % e)
            return
        self.preview.configure(image=self.photo, text="")
        self.preview.place(relx=0.5, rely=0.5, anchor="center")

    def quick(self, key):
        d = self.device
        if not d or not d.get("ok"):
            self.append("sys", "Телефон не подключён — кнопка недоступна.")
            return

        serial = d["serial"]

        def go():
            if key == "home":
                rc, out = adb_cmd(serial, ["shell", "am", "start", "-a",
                                           "android.intent.action.MAIN", "-c",
                                           "android.intent.category.HOME"])
                if rc != 0 or "Error" in out:
                    rc, out = adb_cmd(serial, ["shell", "input", "keyevent", "3"])
            else:
                rc, out = adb_cmd(serial, ["shell", "input", "keyevent",
                                           str(phone.KEYCODES[key])])
            if rc != 0 or "INJECT_EVENTS" in out:
                self.q.put(("sys", "Кнопка «%s» не сработала: MIUI блокирует "
                                   "программные нажатия. Включите «Отладка по USB "
                                   "(настройки безопасности)» — кнопка «Нажатия» "
                                   "откроет нужный раздел." % key))
            elif key in ("home", "back"):
                self.q.put(("sys", "Нажал «%s»." % ("Домой" if key == "home"
                                                    else "Назад")))

        threading.Thread(target=go, daemon=True).start()

    def quick_shot(self):
        d = self.device
        if not d or not d.get("ok"):
            self.append("sys", "Телефон не подключён — снимок недоступен.")
            return
        threading.Thread(target=self._save_shot, args=(d["serial"],), daemon=True).start()

    def fix_inject(self):
        d = self.device or {}
        if not d.get("ok"):
            messagebox.showinfo("Нажатия", "Сначала подключите телефон по USB.")
            return

        def go():
            try:
                subprocess.run([self.python or sys.executable, PHONE_PY, "settings",
                                "developer"], capture_output=True, timeout=40,
                               stdin=subprocess.DEVNULL, creationflags=0x08000000)
            except Exception as e:  # noqa: BLE001
                self.q.put(("err", "не удалось открыть «Для разработчиков»: %s" % e))

        threading.Thread(target=go, daemon=True).start()
        messagebox.showinfo(
            "Разрешить нажатия",
            "На телефоне открыт раздел «Для разработчиков».\n\n"
            "Найдите пункт «Отладка по USB (настройки безопасности)»\n"
            "(в некоторых прошивках — «Отладка по USB (безопасность)»)\n"
            "и включите его. Телефон попросит подтвердить — нажмите «ОК».\n\n"
            "После этого агент сможет нажимать кнопки на экране.\n"
            "Пока пункт выключен, доступны только открытие настроек,\n"
            "включение Wi-Fi и запуск приложений.")

    def _save_shot(self, serial):
        im = adb_frame(serial, timeout=25)
        if im is None:
            self.q.put(("err", "не удалось снять экран — разблокируйте телефон"))
            return
        path = os.path.join(WORKSPACE, "shot_%s.png" % time.strftime("%H%M%S"))
        try:
            im.convert("RGB").save(path, "PNG")
        except Exception as e:  # noqa: BLE001
            self.q.put(("err", "не удалось сохранить снимок: %s" % e))
            return
        self.q.put(("frame", im))
        self.q.put(("sys", "Снимок сохранён: " + path))
        try:
            subprocess.Popen(["explorer", "/select,", path], close_fds=True)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------- agent
    def send(self):
        if self.busy:
            return
        if getattr(self, "_ph", False):
            return
        text = self.entry.get("1.0", "end").strip()
        if not text:
            return
        self.entry.delete("1.0", "end")
        self.entry.focus_set()
        self._ph = False
        self.append("user", text)
        self.history.append(("user", text))
        self._save_conversation()
        self._start_agent(text)

    def _prompt(self, text):
        head = DEFAULT_PROMPT_HEAD
        ctx = ""
        recent = self.history[:-1][-6:]
        if recent:
            lines = ["Недавний диалог:"]
            for role, t in recent:
                t = " ".join(t.split())
                lines.append(("Пользователь: " if role == "user" else "Агент: ")
                             + (t[:350] + ("…" if len(t) > 350 else "")))
            ctx = "\n".join(lines) + "\n\n"
        return head + ctx + "Задача пользователя:\n" + text

    def _start_agent(self, text):
        oc = find_opencode()
        if not oc:
            self.append("err", "opencode не найден. Установите OpenCode CLI и повторите.")
            return
        if not self.python:
            self.append("err", "Не найден Python — он нужен MCP-серверу телефона.")
            return
        d = self.device or {}
        if not d.get("ok"):
            self.append("err", "телефон не подключён")
            return

        self.busy = True
        run_id = object()
        self._run = run_id
        self._seen_parts.clear()
        self._inject_warned = False
        self.send_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        self.status_lbl.configure(text="агент работает…", fg=BLUE)
        self._t0 = time.time()
        self._ticks = 0
        self._tick()
        keep_awake_async(self.python)

        cmd = [oc, "run", "--auto", "--format", "json", "--standalone",
               "--agent", (self.cfg.get("agent") or "phone"),
               "--title", "Phone Agent", "--archived"]
        model = (self.cfg.get("model") or "").strip()
        if model:
            cmd += ["--model", model]
        cmd.append(self._prompt(text))
        log("start model=%s | task=%s" % (model or "default", " ".join(text.split())[:200]))

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        def worker():
            try:
                self.proc = subprocess.Popen(
                    cmd, cwd=WORKSPACE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL, env=env, creationflags=0x08000000,
                    text=True, encoding="utf-8", errors="replace", bufsize=1)
            except OSError as e:
                self.q.put(("err", "не удалось запустить opencode: %s" % e))
                self.q.put(("done", (run_id, -1)))
                return
            assert self.proc.stdout is not None
            try:
                for raw in self.proc.stdout:
                    line = ANSI_RE.sub("", raw).strip()
                    if not line or line.startswith(">"):
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        log("non-json: " + line[:200])
                        continue
                    self._handle_event(ev)
            except Exception as e:  # noqa: BLE001
                log("worker error: %r" % e)
                self.q.put(("err", "ошибка чтения ответа агента: %s" % e))
            rc = self.proc.wait()
            self.q.put(("done", (run_id, rc)))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_event(self, ev):
        t = ev.get("type")
        part = ev.get("part") or {}
        pid = part.get("id") or part.get("partID")
        if t == "text":
            if pid in self._seen_parts:
                return
            self._seen_parts.add(pid)
            txt = (part.get("text") or "").strip()
            if txt:
                self.q.put(("text", txt))
                self.history.append(("agent", txt))
        elif t == "tool_use":
            if pid in self._seen_parts:
                return
            self._seen_parts.add(pid)
            tool = part.get("tool") or "tool"
            st = part.get("state") or {}
            inp = st.get("input") or {}
            desc = ""
            if tool.startswith("phone"):
                desc = json.dumps(inp, ensure_ascii=False)
            else:
                for k in ("command", "filePath", "path", "pattern", "description"):
                    if inp.get(k):
                        desc = str(inp[k])
                        break
            desc = " ".join(desc.split())
            if len(desc) > 180:
                desc = desc[:180] + "…"
            if tool == "shell" and "phone.py" in desc:
                m = re.search(r"phone\.py\"?\s+([a-z-]+)([^\n]*)", desc)
                if m:
                    desc = m.group(1) + (m.group(2) or "")
            raw_out = str(st.get("output") or "")
            raw_err = str(st.get("error") or "")
            out = (raw_out or raw_err).strip().splitlines()
            tail = ""
            if out:
                tail = " → " + out[0][:120]
            if st.get("status") == "error":
                tail = " ✖ " + (out[0][:120] if out else "ошибка")
                if ("INJECT_EVENTS" in raw_out + raw_err
                        or "Отладка по USB" in raw_out + raw_err):
                    if not getattr(self, "_inject_warned", False):
                        self._inject_warned = True
                        self.q.put(("sys", "⚠️ Телефон блокирует программные нажатия "
                                          "(так на MIUI). Включите: Настройки → Для "
                                          "разработчиков → «Отладка по USB (настройки "
                                          "безопасности)», подтвердите — и повторите "
                                          "задачу. Пока выключено, я могу открывать "
                                          "разделы настроек и включать Wi-Fi."))
            log("tool %s %s %s" % (tool, desc[:200], tail[:160]))
            self.q.put(("tool", "⚙ %s %s%s" % (tool, desc, tail)))
        elif t == "error":
            err = part.get("error") or ev.get("error") or {}
            msg = err.get("message") if isinstance(err, dict) else str(err)
            self.q.put(("err", msg or "ошибка агента"))

    def _tick(self):
        if not self.busy:
            return
        self._ticks += 1
        dots = "." * (self._ticks % 4)
        self.status_lbl.configure(text="агент работает" + dots, fg=BLUE)
        self.stop_btn.configure(text="Стоп %ds" % int(time.time() - self._t0))
        if time.time() - self._t0 > 900:
            self.stop()
            self.append("err", "таймаут 15 минут — остановлено")
            return
        self.root.after(1000, self._tick)

    def _on_done(self, payload):
        run_id, rc = payload
        if run_id is not self._run:
            return
        self.busy = False
        self.send_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled", text="Стоп")
        self.status_lbl.configure(text="готово", fg=GREEN)
        if rc != 0:
            self.append("err", "агент завершился с кодом %s" % rc)
        dur = int(time.time() - self._t0) if hasattr(self, "_t0") else 0
        log("done rc=%s dur=%ss" % (rc, dur))
        self.append("sys", "— готово за %d с —" % dur)
        self._save_conversation()
        self.proc = None
        d = self.device or {}
        if d.get("ok"):
            threading.Thread(target=self._refresh_once, args=(d["serial"],), daemon=True).start()

    def _refresh_once(self, serial):
        im = adb_frame(serial, timeout=25)
        if im is not None:
            self.q.put(("frame", im))

    def stop(self):
        if self.proc:
            try:
                subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                               capture_output=True, creationflags=0x08000000)
            except Exception:  # noqa: BLE001
                pass
            self.append("sys", "остановлено пользователем")
            self.busy = False
            self.send_btn.configure(state="normal")
            self.stop_btn.configure(state="disabled", text="Стоп")
            self.status_lbl.configure(text="остановлено", fg=YELLOW)
            self.proc = None

    def new_dialog(self):
        if self.busy:
            return
        self._save_conversation()
        self.history.clear()
        self.transcript = []
        self._dialog_id = int(time.time() * 1000)
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self.append("sys", "Новый диалог. Чем помочь с телефоном?")

    # ----------------------------------------------------------------- history
    def _save_conversation(self):
        try:
            if not any(k == "user" for k, _ in self.transcript):
                return False
            title = next(t for k, t in self.transcript if k == "user")
            title = " ".join(title.split())[:90]
            msgs = [[k, (t[:4000] if isinstance(t, str) else str(t))]
                    for k, t in self.transcript]
            entry = {"id": self._dialog_id, "title": title,
                     "time": time.strftime("%d.%m.%Y %H:%M"), "messages": msgs}
            convs = load_history()
            for i, c in enumerate(convs):
                if c.get("id") == self._dialog_id:
                    convs[i] = entry
                    break
            else:
                convs.insert(0, entry)
            save_history(convs)
            log("history saved: %s (%d messages)" % (title, len(msgs)))
            self._update_history_btn()
            return True
        except Exception as e:  # noqa: BLE001
            log("save conversation failed: %r" % e)
            return False

    def _update_history_btn(self):
        try:
            n = len(load_history())
            self.hist_btn.configure(text=("История · %d" % n) if n else "История")
        except Exception:  # noqa: BLE001
            pass

    def _restore_conversation(self, conv):
        self._save_conversation()
        self.history.clear()
        self.transcript = []
        self._dialog_id = conv.get("id") or int(time.time() * 1000)
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")
        self.append("sys", "Диалог от %s" % (conv.get("time") or "ранее"))
        for item in conv.get("messages") or []:
            if isinstance(item, (list, tuple)) and len(item) == 2:
                kind, text = item
                self.append(str(kind), str(text))
                if kind in ("user", "agent"):
                    self.history.append((str(kind), str(text)))

    def show_history(self):
        top = tk.Toplevel(self.root)
        top.title("История диалогов")
        top.configure(bg=BG)
        top.geometry("720x480")
        top.minsize(520, 340)
        top.transient(self.root)
        top.grab_set()

        pad = tk.Frame(top, bg=BG)
        pad.pack(fill="both", expand=True, padx=18, pady=16)
        tk.Label(pad, text="ИСТОРИЯ ДИАЛОГОВ", bg=BG, fg=MUT,
                 font=("Segoe UI Semibold", 8)).pack(anchor="w", pady=(0, 8))

        wrap = tk.Frame(pad, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        wrap.pack(fill="both", expand=True)
        lb = tk.Listbox(wrap, bg=CARD, fg=TEXT, relief="flat", bd=0,
                        font=("Segoe UI", 10), selectbackground=SEL,
                        selectforeground=TEXT, activestyle="none",
                        highlightthickness=0)
        sb = tk.Scrollbar(wrap, command=lb.yview, width=10, relief="flat",
                          bg=CARD2, troughcolor=CARD, bd=0, highlightthickness=0)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        lb.pack(side="left", fill="both", expand=True)

        convs = load_history()

        def refill():
            lb.delete(0, "end")
            if not convs:
                lb.insert("end", "История пуста")
            for c in convs:
                lb.insert("end", "%s   %s" % (c.get("time") or "", c.get("title") or ""))

        refill()

        def open_sel(_e=None):
            idx = lb.curselection()
            if not idx or not convs:
                return
            i = idx[0]
            if i >= len(convs):
                return
            self._restore_conversation(convs[i])
            top.destroy()

        def delete_sel():
            idx = lb.curselection()
            if not idx or not convs:
                return
            i = idx[0]
            if i >= len(convs):
                return
            if convs[i].get("id") == self._dialog_id:
                self._save_conversation()
            convs.pop(i)
            save_history(convs)
            self._update_history_btn()
            refill()

        lb.bind("<Double-Button-1>", open_sel)

        row = tk.Frame(pad, bg=BG)
        row.pack(fill="x", pady=(12, 0))
        tk.Button(row, text="Открыть", command=open_sel, bg=GREEN, fg="#08130c",
                  relief="flat", font=("Segoe UI Semibold", 10), padx=18, pady=6,
                  cursor="hand2").pack(side="left")
        tk.Button(row, text="Удалить", command=delete_sel, bg=CARD, fg=RED,
                  relief="flat", font=("Segoe UI", 10), padx=14, pady=6,
                  cursor="hand2").pack(side="left", padx=8)
        tk.Button(row, text="Закрыть", command=top.destroy, bg=CARD, fg=TEXT,
                  relief="flat", font=("Segoe UI", 10), padx=14, pady=6,
                  cursor="hand2").pack(side="right")

    # ------------------------------------------------------------------ dialogs
    def _fill_models(self, models):
        self._models = models or []
        cb = getattr(self, "_model_cb", None)
        if cb is not None:
            try:
                cb.configure(values=self._models)
            except tk.TclError:
                pass

    def show_settings(self):
        top = tk.Toplevel(self.root)
        top.title("Настройки")
        top.configure(bg=BG)
        top.geometry("620x620")
        top.minsize(560, 540)
        top.transient(self.root)
        top.grab_set()

        pad = tk.Frame(top, bg=BG)
        pad.pack(fill="both", expand=True, padx=20, pady=16)

        tk.Label(pad, text="Модель агента", bg=BG, fg=MUT,
                 font=("Segoe UI", 9)).pack(anchor="w")
        m = ttk.Combobox(pad, values=self._models, font=("Consolas", 10))
        m.insert(0, self.cfg.get("model", ""))
        m.pack(fill="x", ipady=3, pady=(4, 2))
        self._model_cb = m
        tk.Label(pad, text="Выберите из списка или впишите вручную (например "
                           "opencode/big-pickle, opencode/grok-code). Пусто — модель "
                           "по умолчанию.",
                 bg=BG, fg=HINT, font=("Segoe UI", 8), justify="left",
                 wraplength=560).pack(anchor="w")

        def load_models():
            oc = o.get().strip() or find_opencode()
            models = opencode_models(oc)
            if models:
                self.q.put(("models", models))
            else:
                self.q.put(("sys", "Не удалось получить список моделей — можно вписать "
                                   "название вручную."))

        tk.Button(pad, text="Загрузить список моделей", command=lambda: threading.Thread(
            target=load_models, daemon=True).start(), bg=CARD, fg=TEXT, relief="flat",
            font=("Segoe UI", 9), padx=10, pady=4, cursor="hand2",
            highlightthickness=1, highlightbackground=LINE).pack(anchor="w", pady=(6, 0))

        tk.Label(pad, text="Агент (набор правил и инструментов)", bg=BG, fg=MUT,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(14, 0))
        agents = ["phone"]
        try:
            adir = os.path.join(WORKSPACE, ".opencode", "agents")
            for fn in sorted(os.listdir(adir)):
                if fn.endswith(".md"):
                    agents.append(os.path.splitext(fn)[0])
        except OSError:
            pass
        a = ttk.Combobox(pad, values=sorted(set(agents)), font=("Consolas", 10))
        a.insert(0, self.cfg.get("agent", "phone"))
        a.pack(fill="x", ipady=3, pady=(4, 2))
        tk.Label(pad, text="phone — встроенный агент для телефона. Свой агент можно "
                           "положить в workspace\\.opencode\\agents\\имя.md.",
                 bg=BG, fg=HINT, font=("Segoe UI", 8), justify="left",
                 wraplength=560).pack(anchor="w")

        tk.Label(pad, text="Фон приложения", bg=BG, fg=MUT,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(14, 0))
        tvar = tk.StringVar(value=self.cfg.get("theme", "dark"))
        trow = tk.Frame(pad, bg=BG)
        trow.pack(anchor="w", pady=(4, 0))
        for key, label in (("light", "Белый"), ("gray", "Серый"), ("dark", "Тёмный")):
            tk.Radiobutton(trow, text=label, variable=tvar, value=key, bg=BG,
                           fg=TEXT, selectcolor=CARD2, activebackground=BG,
                           activeforeground=TEXT, font=("Segoe UI", 10),
                           highlightthickness=0).pack(side="left", padx=(0, 14))

        tk.Label(pad, text="Путь к opencode (пусто = авто)", bg=BG, fg=MUT,
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(14, 0))
        o = tk.Entry(pad, bg=CARD2, fg=TEXT, insertbackground=TEXT, relief="flat",
                     font=("Consolas", 9), highlightthickness=1,
                     highlightbackground=LINE)
        o.insert(0, self.cfg.get("opencode", ""))
        o.pack(fill="x", ipady=6, pady=(4, 0))
        tk.Label(pad, text="Найдено: " + (find_opencode() or "не найдено"),
                 bg=BG, fg=HINT, font=("Segoe UI", 8)).pack(anchor="w")

        def apply():
            self.cfg["model"] = m.get().strip()
            self.cfg["agent"] = a.get().strip() or "phone"
            self.cfg["opencode"] = o.get().strip()
            if self.cfg["opencode"]:
                os.environ["PHONEAGENT_OPENCODE"] = self.cfg["opencode"]
            save_config(self.cfg)
            self._update_foot()
            top.destroy()
            if tvar.get() != THEME:
                self.cfg["theme"] = tvar.get()
                self.cfg["geometry"] = self.root.geometry()
                self._save_conversation()
                save_config(self.cfg)
                if messagebox.askyesno("Фон приложения",
                                       "Чтобы применить фон, приложение нужно "
                                       "перезапустить. Перезапустить сейчас?"):
                    restart_app(self.root)
                else:
                    self.cfg["theme"] = THEME
                    save_config(self.cfg)

        row = tk.Frame(pad, bg=BG)
        row.pack(fill="x", pady=(18, 0))
        tk.Button(row, text="Сохранить", command=apply, bg=GREEN, fg="#08130c",
                  relief="flat", font=("Segoe UI Semibold", 10), padx=18, pady=6,
                  cursor="hand2").pack(side="left")
        tk.Button(row, text="Отмена", command=top.destroy, bg=CARD, fg=TEXT,
                  relief="flat", font=("Segoe UI", 10), padx=16, pady=6,
                  cursor="hand2").pack(side="left", padx=8)

    def show_help(self):
        top = tk.Toplevel(self.root)
        top.title("Как подключить телефон")
        top.configure(bg=BG)
        top.geometry("620x520")
        top.transient(self.root)
        txt = tk.Text(top, bg=CARD, fg=TEXT, relief="flat", wrap="word",
                      font=("Segoe UI", 10), padx=18, pady=16, bd=0)
        txt.pack(fill="both", expand=True, padx=14, pady=14)
        txt.insert("1.0", HELP_TEXT)
        txt.configure(state="disabled")

    # -------------------------------------------------------------------- misc


HELP_TEXT = """КАК ПОДКЛЮЧИТЬ ANDROID-ТЕЛЕФОН
==================================

1. На телефоне: Настройки → О телефоне → 7 раз нажмите «Номер сборки».
2. Настройки → Система → Для разработчиков → включите «Отладка по USB».
3. Подключите кабель к компьютеру. На телефоне появится запрос —
   нажмите «Разрешить» (можно поставить «Всегда разрешать»).
4. Если агент не может нажимать по экрану (пишет про INJECT_EVENTS):
   Настройки → Для разработчиков → включите
   «Отладка по USB (настройки безопасности)» и подтвердите.
   Там же это делает кнопка «Нажатия» в приложении.
   Кнопки «Домой» и «Снимок» работают и без этого пункта, а «Назад»
   и нажатия по экрану — только после его включения.

Индикатор вверху справа должен стать зелёным.

КАК ПОЛЬЗОВАТЬСЯ
================
Напишите задачу обычными словами, например:
 • «открой настройки и включи Wi-Fi»
 • «установи будильник на 7:30»
 • «открой Telegram и покажи последние чаты»
 • «выключи уведомления»
Агент сам смотрит экран, нажимает кнопки и отчитывается.

«Новый диалог» сохраняет текущую переписку, «История» возвращает её.
В «Настройках» можно сменить модель, агента и фон: белый, серый или тёмный.

ЧТО ВАЖНО ЗНАТЬ
===============
• Агент работает через adb, поэтому телефон должен быть разблокирован;
  при PIN/графике разблокируйте вручную.
• Кириллицу через adb ввести нельзя — только латиницу/цифры.
  Русский текст можно набрать на телефоне вручную.
• Платежи, пароли и удаление данных агент не делает без явной просьбы —
  лучше не просите.
• iPhone на Windows не поддерживается (нужен macOS и iPhone Mirroring).
• Каждый запрос может занимать 20–90 секунд: агент реально смотрит экран,
  нажимает и перепроверяет.

ФАЙЛЫ
=====
Папка программы: та, где лежит PhoneAgent.exe (или app.py)
Снимки и рабочая папка агента: workspace\\
Настройки: config.json
"""


def main():
    root = tk.Tk()
    app = App(root)

    task = " ".join(a for a in sys.argv[1:] if not a.startswith("-")).strip()
    if task:
        app.entry.delete("1.0", "end")
        app.entry.insert("1.0", task)
        app._ph = False
        root.after(1500, app.send)

    def on_close():
        if app.busy:
            if not messagebox.askokcancel("Агент работает",
                                          "Агент ещё работает. Всё равно закрыть?"):
                return
            app.stop()
        try:
            app._save_conversation()
            app.cfg["geometry"] = root.geometry()
            save_config(app.cfg)
        except Exception:  # noqa: BLE001
            pass
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.mainloop()


if __name__ == "__main__":
    main()
