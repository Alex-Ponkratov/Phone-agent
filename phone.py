#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
phone.py - мост между агентом и Android-телефоном через adb.

Вывод - UTF-8 JSON (кроме коротких OK-строк), чтобы агент читал его без проблем
с кодировками Windows.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.path.join(HERE, "workspace")
os.makedirs(WORKSPACE, exist_ok=True)

ADB_CACHE = os.path.join(HERE, "adb_path.txt")

try:  # всегда UTF-8, независимо от кодировки консоли Windows
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    sys.stderr.reconfigure(encoding="utf-8", newline="\n")
except Exception:  # noqa: BLE001
    pass


# --------------------------------------------------------------------------- adb

def find_adb():
    cands = [
        os.environ.get("PHONEAGENT_ADB"),
        shutil.which("adb"),
        os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\adb.exe"),
        r"C:\platform-tools\adb.exe",
        r"C:\adb\adb.exe",
    ]
    try:
        with open(ADB_CACHE, "r", encoding="utf-8") as f:
            cands.insert(0, f.read().strip())
    except OSError:
        pass
    # adb рядом с этим файлом (если когда-нибудь положим platform-tools сюда)
    cands.append(os.path.join(HERE, "platform-tools", "adb.exe"))
    for c in cands:
        if c and os.path.isfile(c):
            return c
    # поиск внутри WinGet
    root = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Packages")
    try:
        for name in os.listdir(root):
            if name.lower().startswith("google.platformtools"):
                p = os.path.join(root, name, "platform-tools", "adb.exe")
                if os.path.isfile(p):
                    return p
    except OSError:
        pass
    return None


ADB = find_adb()


def _base():
    if not ADB:
        die("adb не найден. Установите Android Platform Tools и добавьте adb в PATH.")
    return [ADB]


def run(args, binary=False, timeout=60):
    cmd = _base() + args
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           stdin=subprocess.DEVNULL,
                           creationflags=0x08000000)  # CREATE_NO_WINDOW
    except subprocess.TimeoutExpired:
        die("adb не ответил за %d сек: %s" % (timeout, " ".join(args)))
    if binary:
        return p.returncode, p.stdout, p.stderr
    out = p.stdout.decode("utf-8", "replace")
    err = p.stderr.decode("utf-8", "replace")
    return p.returncode, out, err


def die(msg, code=1):
    print(json.dumps({"ok": False, "error": msg}, ensure_ascii=False))
    sys.exit(code)


def ok(**kw):
    kw.setdefault("ok", True)
    print(json.dumps(kw, ensure_ascii=False))
    sys.exit(0)


# ----------------------------------------------------------------------- devices

def device_serial():
    code, out, err = run(["devices", "-l"])
    rows = []
    for line in out.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        parts = line.split()
        serial, state = parts[0], parts[1] if len(parts) > 1 else "?"
        extra = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        rows.append({"serial": serial, "state": state, "model": extra.get("model", "")})
    ready = [r for r in rows if r["state"] == "device"]
    if ready:
        return ready[0]["serial"]
    if rows:
        st = rows[0]["state"]
        if st == "unauthorized":
            die("Телефон подключён, но не разрешён. Разблокируйте телефон и нажмите "
                "«Разрешить отладку по USB» в появившемся окне.")
        die("Устройство в состоянии '%s'. Переподключите USB или выполните adb kill-server." % st)
    die("Телефон не подключён. Включите «Отладка по USB» и подключите кабель.")


def sh(args, **kw):
    return run(["-s", device_serial(), "shell"] + args, **kw)


def sh_out(args, **kw):
    code, out, err = sh(args, **kw)
    return out


# -------------------------------------------------------------------- ui screen

BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")


def dump_screen(xml_path=None):
    remote = "/data/local/tmp/phoneagent_ui.xml"
    if not xml_path:
        last = ""
        for _ in range(3):
            sh(["rm", "-f", remote])
            code, out, err = sh(["uiautomator", "dump", remote], timeout=15)
            last = (out + err).strip()
            if "dumped" in last.lower():
                break
            time.sleep(0.7)
        if "dumped" not in last.lower():
            die("Не удалось прочитать экран (uiautomator): %s. Разблокируйте "
                "телефон и повторите." % last[:300])
        code, data, err = run(["-s", device_serial(), "exec-out", "cat", remote],
                              binary=True, timeout=15)
        xml = data.decode("utf-8", "replace")
    else:
        with open(xml_path, "r", encoding="utf-8", errors="replace") as f:
            xml = f.read()

    start = xml.find("<?xml")
    if start > 0:
        xml = xml[start:]
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as e:
        die("Не удалось разобрать XML интерфейса: %s" % e)

    nodes = []
    for n in root.iter("node"):
        text = (n.get("text") or "").strip()
        desc = (n.get("content-desc") or "").strip()
        cls = (n.get("class") or "").split(".")[-1]
        rid = (n.get("resource-id") or "").split("/")[-1]
        clickable = n.get("clickable") == "true"
        if not (text or desc or (clickable and rid)):
            continue
        m = BOUNDS_RE.match(n.get("bounds") or "")
        if not m:
            continue
        x1, y1, x2, y2 = map(int, m.groups())
        if x2 <= x1 or y2 <= y1:
            continue
        item = {"t": text, "d": desc, "c": cls, "id": rid,
                "b": [x1, y1, x2, y2],
                "tap": [(x1 + x2) // 2, (y1 + y2) // 2]}
        if clickable:
            item["click"] = True
        nodes.append(item)

    nodes.sort(key=lambda i: (i["b"][1], i["b"][0]))
    w = max((n["b"][2] for n in nodes), default=0)
    h = max((n["b"][3] for n in nodes), default=0)
    return w, h, nodes


def _wh(bounds):
    m = BOUNDS_RE.match(bounds or "")
    if not m:
        return 0, 0
    return int(m.group(3)), int(m.group(4))


def screen_info():
    out = sh_out(["dumpsys", "window", "displays"]) or ""
    return out


# ----------------------------------------------------------------------- actions

KEYCODES = {
    "home": 3, "back": 4, "call": 5, "endcall": 6, "up": 19, "down": 20,
    "left": 21, "right": 22, "volume-up": 24, "volume-down": 25, "power": 26,
    "camera": 27, "tab": 61, "space": 62, "enter": 66, "delete": 67,
    "menu": 82, "escape": 111, "forward": 125, "wake": 224, "sleep": 223,
    "recents": 187, "app-switch": 187, "volume-mute": 164,
}

INJECT_HINT = ("Телефон запрещает программные нажатия (так бывает на MIUI/HyperOS). "
               "Включите в «Для разработчиков» пункт «Отладка по USB (настройки "
               "безопасности)» / «USB debugging (Security settings)», подтвердите — "
               "после этого нажатия заработают. Пока он выключен, доступны только "
               "запуск приложений (phone_launch_app) и разделы настроек "
               "(phone_open_settings).")


def act(args, action):
    """Выполнить input-команду и превратить ошибку в понятное сообщение."""
    code, out, err = sh(args)
    msg = (out or "") + (err or "")
    if "INJECT_EVENTS" in msg or "SecurityException" in msg:
        die(INJECT_HINT)
    if code != 0:
        die("%s не сработал: %s" % (action, msg.strip()[:300]))


def tap(x, y):
    act(["input", "tap", str(x), str(y)], "tap")


def screen_size():
    out = sh_out(["wm", "size"]) or ""
    m = re.search(r"Override size:\s*(\d+)x(\d+)", out) or re.search(r"Physical size:\s*(\d+)x(\d+)", out)
    if m:
        return int(m.group(1)), int(m.group(2))
    return 1080, 2400


def scroll(direction="down", amount=0.5):
    w, h = screen_size()
    cx = w // 2
    if direction in ("down", "up"):
        y1, y2 = int(h * 0.75), int(h * 0.25)
        if direction == "down":
            y1, y2 = y2, y1
        act(["input", "swipe", str(cx), str(int(h * 0.7)), str(cx), str(int(h * 0.3)), "300"],
            "прокрутка")
    else:
        if direction == "left":
            act(["input", "swipe", str(int(w * 0.8)), str(h // 2), str(int(w * 0.2)), str(h // 2), "300"],
                "прокрутка")
        else:
            act(["input", "swipe", str(int(w * 0.2)), str(h // 2), str(int(w * 0.8)), str(h // 2), "300"],
                "прокрутка")


APPS = {
    "settings": "com.android.settings",
    "настройки": "com.android.settings",
    "chrome": "com.android.chrome",
    "youtube": "com.google.android.youtube",
    "telegram": "org.telegram.messenger",
    "whatsapp": "com.whatsapp",
    "vk": "com.vkontakte.android",
    "camera": "com.android.camera",
    "камера": "com.android.camera",
    "gallery": "com.google.android.apps.photos",
    "photos": "com.google.android.apps.photos",
    "phone": "com.android.dialer",
    "dialer": "com.android.dialer",
    "messages": "com.google.android.apps.messaging",
    "sms": "com.google.android.apps.messaging",
    "contacts": "com.android.contacts",
    "calc": "com.google.android.calculator",
    "calculator": "com.google.android.calculator",
    "clock": "com.google.android.deskclock",
    "files": "com.google.android.documentsui",
    "store": "com.android.vending",
    "play": "com.android.vending",
    "browser": "com.android.browser",
}


def launch(app):
    pkg = APPS.get(app.lower().strip(), app)
    code, out, err = sh(["monkey", "-p", pkg, "-c", "android.intent.category.LAUNCHER", "1"])
    if code != 0 or "No activities found" in out:
        die("Не удалось запустить '%s'. Проверьте имя пакета через 'apps'." % app)


SETTINGS_INTENTS = {
    "wifi": "android.settings.WIFI_SETTINGS",
    "bluetooth": "android.settings.BLUETOOTH_SETTINGS",
    "data": "android.settings.DATA_ROAMING_SETTINGS",
    "mobile": "android.settings.NETWORK_OPERATOR_SETTINGS",
    "apps": "android.settings.APPLICATION_SETTINGS",
    "display": "android.settings.DISPLAY_SETTINGS",
    "sound": "android.settings.SOUND_SETTINGS",
    "battery": "android.settings.BATTERY_SAVER_SETTINGS",
    "storage": "android.settings.INTERNAL_STORAGE_SETTINGS",
    "location": "android.settings.LOCATION_SOURCE_SETTINGS",
    "language": "android.settings.LOCALE_SETTINGS",
    "date": "android.settings.DATE_SETTINGS",
    "developer": "android.settings.APPLICATION_DEVELOPMENT_SETTINGS",
    "about": "android.settings.DEVICE_INFO_SETTINGS",
    "security": "android.settings.SECURITY_SETTINGS",
    "notifications": "android.settings.NOTIFICATION_SETTINGS",
    "accessibility": "android.settings.ACCESSIBILITY_SETTINGS",
    "keyboard": "android.settings.INPUT_METHOD_SETTINGS",
    "privacy": "android.settings.PRIVACY_SETTINGS",
}


def open_settings_section(section):
    s = (section or "").strip()
    action = SETTINGS_INTENTS.get(s.lower(), s)
    sh(["am", "force-stop", "com.android.settings"])
    time.sleep(0.3)
    code, out, err = sh(["am", "start", "-a", action])
    msg = (out + err).strip()
    if "Error" in msg or "Exception" in msg:
        die("Не удалось открыть раздел '%s': %s" % (section, msg[:300]))
    time.sleep(1.0)
    after = current_activity()
    if "com.android.settings" not in after:
        sh(["am", "start", "-a", action])
        time.sleep(1.0)
        after = current_activity()
    if "com.android.settings" not in after:
        die("Раздел '%s' не открылся (сейчас на экране: %s). Попробуйте "
            "phone_launch_app settings." % (section, after[:200]))
    return after


def wifi_set(state):
    state = state.lower().strip()
    if state not in ("on", "off"):
        die("wifi: укажите on или off")
    act(["svc", "wifi", "enable" if state == "on" else "disable"], "Wi-Fi")
    time.sleep(1.2)
    code, out, err = sh(["settings", "get", "global", "wifi_on"])
    val = out.strip()
    return {"wifi_on": val == "1"}


def current_activity():
    out = sh_out(["dumpsys", "activity", "activities"]) or ""
    for line in out.splitlines():
        if "mResumedActivity" in line or "ResumedActivity" in line:
            return _short_activity(line)
    out = sh_out(["dumpsys", "window"]) or ""
    for line in out.splitlines():
        if "mCurrentFocus" in line:
            return _short_activity(line)
    return ""


def _short_activity(line):
    m = re.search(r"ActivityRecord\{[^}]*?\su\d+\s+(\S+)", line)
    if m:
        return m.group(1)
    m = re.search(r"mCurrentFocus=Window\{[^}]*?\su\d+\s+(\S+)", line)
    if m:
        return m.group(1)
    return line.strip()


def input_text(text):
    if any(ord(ch) > 127 for ch in text):
        die("adb умеет вводить только латиницу/цифры. Для кириллицы нужна клавиатура "
            "ADB Keyboard или ввод вручную. Текст: %r" % text)
    esc = text.replace("\\", "\\\\").replace(" ", "%s")
    for ch in '()<>|;&*^"\'`$':
        esc = esc.replace(ch, "\\" + ch)
    code, out, err = sh(["input", "text", esc])
    msg = (out or "") + (err or "")
    if "INJECT_EVENTS" in msg or "SecurityException" in msg:
        die(INJECT_HINT)
    if code != 0:
        die("ввод текста не сработал: %s" % msg.strip()[:300])


def screenshot_bytes():
    code, data, err = run(["-s", device_serial(), "exec-out", "screencap", "-p"],
                          binary=True, timeout=60)
    if not data.startswith(b"\x89PNG"):
        data = data.replace(b"\r\n", b"\n")
    if not data.startswith(b"\x89PNG"):
        die("screencap вернул не PNG: %r" % data[:80])
    return data


# ------------------------------------------------------------------------ main

def main():
    ap = argparse.ArgumentParser(description="Управление Android-телефоном через adb")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("devices")
    sub.add_parser("info")
    sub.add_parser("current")
    sub.add_parser("apps")

    p = sub.add_parser("screen")
    p.add_argument("--xml", help="разобрать локальный XML вместо телефона")

    p = sub.add_parser("screenshot")
    p.add_argument("path", nargs="?")
    p.add_argument("--scale", type=int, default=0, help="уменьшить ширину, px")

    p = sub.add_parser("tap")
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)

    p = sub.add_parser("long-press")
    p.add_argument("x", type=int)
    p.add_argument("y", type=int)

    p = sub.add_parser("tap-text")
    p.add_argument("text")

    p = sub.add_parser("swipe")
    p.add_argument("x1", type=int)
    p.add_argument("y1", type=int)
    p.add_argument("x2", type=int)
    p.add_argument("y2", type=int)
    p.add_argument("ms", type=int, nargs="?", default=300)

    p = sub.add_parser("scroll")
    p.add_argument("direction", choices=["up", "down", "left", "right"])

    p = sub.add_parser("text")
    p.add_argument("text")

    p = sub.add_parser("key")
    p.add_argument("name", help="|".join(sorted(KEYCODES)))

    p = sub.add_parser("start")
    p.add_argument("app", help="пакет или имя: settings, chrome, telegram...")

    p = sub.add_parser("wait")
    p.add_argument("seconds", type=float)

    sub.add_parser("unlock")
    sub.add_parser("keepawake", help="не давать экрану гаснуть, пока подключён USB")

    p = sub.add_parser("settings", help="открыть раздел настроек")
    p.add_argument("section", help="wifi, bluetooth, display, about, developer, "
                                   "security, notifications, apps... или android.settings.*")

    p = sub.add_parser("wifi", help="включить/выключить Wi-Fi напрямую")
    p.add_argument("state", choices=["on", "off"])

    p = sub.add_parser("url", help="открыть ссылку в браузере")
    p.add_argument("url")

    p = sub.add_parser("dial", help="открыть звонилку с набранным номером")
    p.add_argument("number")

    a = ap.parse_args()

    if a.cmd == "devices":
        code, out, err = run(["devices", "-l"])
        rows = []
        for line in out.splitlines()[1:]:
            line = line.strip()
            if not line:
                continue
            parts = line.split()
            extra = dict(x.split(":", 1) for x in parts[2:] if ":" in x)
            rows.append({"serial": parts[0], "state": parts[1] if len(parts) > 1 else "?",
                         "model": extra.get("model", "")})
        ok(devices=rows, adb=ADB)

    if a.cmd == "info":
        model = sh_out(["getprop", "ro.product.model"]).strip()
        brand = sh_out(["getprop", "ro.product.brand"]).strip()
        ver = sh_out(["getprop", "ro.build.version.release"]).strip()
        sdk = sh_out(["getprop", "ro.build.version.sdk"]).strip()
        w, h = screen_size()
        power = sh_out(["dumpsys", "power"]) or ""
        wake = re.search(r"mWakefulness=(\w+)", power)
        bat = sh_out(["dumpsys", "battery"]) or ""
        level = re.search(r"level: (\d+)", bat)
        code, iout, ierr = sh(["input", "keyevent", "0"], timeout=10)
        can_inject = "INJECT_EVENTS" not in (iout + ierr)
        ok(model=model, brand=brand, android=ver, sdk=sdk, screen=[w, h],
           awake=(wake.group(1) if wake else "?"),
           battery=(level.group(1) + "%" if level else "?"),
           can_inject=can_inject,
           activity=current_activity())

    if a.cmd == "current":
        ok(activity=current_activity())

    if a.cmd == "keepawake":
        code, out, err = sh(["svc", "power", "stayon", "usb"], timeout=15)
        ok(stay_on=code == 0, detail=(out + err).strip()[:200])

    if a.cmd == "apps":
        out = sh_out(["cmd", "package", "query-activities", "-a",
                      "android.intent.action.MAIN", "-c",
                      "android.intent.category.LAUNCHER"]) or ""
        pkgs = sorted(set(re.findall(r"packageName=(\S+)", out)))
        ok(count=len(pkgs), packages=pkgs)

    if a.cmd == "screen":
        w, h, nodes = dump_screen(a.xml)
        activity = "" if a.xml else current_activity()
        ok(screen=[w, h], activity=activity, count=len(nodes), nodes=nodes)

    if a.cmd == "screenshot":
        data = screenshot_bytes()
        path = a.path or os.path.join(WORKSPACE, "screen.png")
        path = os.path.abspath(path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)
        if a.scale:
            try:
                from PIL import Image
                im = Image.open(path)
                ratio = a.scale / float(im.width)
                im = im.resize((a.scale, max(1, int(im.height * ratio))))
                im.save(path)
            except Exception:
                pass
        ok(path=path, bytes=len(data))

    if a.cmd == "tap":
        tap(a.x, a.y)
        ok(tapped=[a.x, a.y])

    if a.cmd == "long-press":
        act(["input", "swipe", str(a.x), str(a.y), str(a.x), str(a.y), "900"], "долгое нажатие")
        ok(long_pressed=[a.x, a.y])

    if a.cmd == "tap-text":
        w, h, nodes = dump_screen()
        q = a.text.casefold().strip()
        cands = []

        def score(n):
            t = (n["t"] or n["d"]).casefold().strip()
            if not t:
                return None
            if t == q:
                return (0, len(t))
            if t.startswith(q):
                return (1, len(t))
            if q in t:
                return (2, len(t))
            if t.replace(" ", "") == q.replace(" ", ""):
                return (3, len(t))
            return None

        for n in nodes:
            s = score(n)
            if s is not None:
                cands.append((s, n))
        if not cands:
            visible = [n["t"] or n["d"] for n in nodes if (n["t"] or n["d"])][:40]
            die("Текст %r не найден. Видимые элементы: %s" % (a.text, visible))
        cands.sort(key=lambda x: x[0])
        n = cands[0][1]
        tap(n["tap"][0], n["tap"][1])
        ok(tapped=n["tap"], matched=(n["t"] or n["d"]),
           bounds=n["b"], activity=current_activity())

    if a.cmd == "swipe":
        act(["input", "swipe", str(a.x1), str(a.y1), str(a.x2), str(a.y2), str(a.ms)], "свайп")
        ok(swiped=[[a.x1, a.y1], [a.x2, a.y2]])

    if a.cmd == "scroll":
        scroll(a.direction)
        ok(scrolled=a.direction)

    if a.cmd == "text":
        input_text(a.text)
        ok(typed=a.text)

    if a.cmd == "key":
        name = a.name.lower().strip()
        if name not in KEYCODES:
            die("Неизвестная клавиша %r. Доступно: %s" % (a.name, ", ".join(sorted(KEYCODES))))
        act(["input", "keyevent", str(KEYCODES[name])], "клавиша " + name)
        ok(key=name)

    if a.cmd == "start":
        launch(a.app)
        time.sleep(1.5)
        ok(started=a.app, activity=current_activity())

    if a.cmd == "wait":
        time.sleep(min(a.seconds, 60))
        ok(waited=a.seconds)

    if a.cmd == "unlock":
        act(["input", "keyevent", "224"], "включение экрана")   # wake
        time.sleep(0.4)
        scroll("up")
        time.sleep(0.4)
        ok(unlocked="swiped", note="если стоит PIN/график — разблокируйте вручную")

    if a.cmd == "settings":
        ok(section=a.section, activity=open_settings_section(a.section))

    if a.cmd == "wifi":
        res = wifi_set(a.state)
        ok(state=a.state, **res)

    if a.cmd == "url":
        url = a.url.strip()
        if not re.match(r"^[a-zA-Z][\w+.-]*://", url):
            url = "https://" + url
        code, out, err = sh(["am", "start", "-a", "android.intent.action.VIEW",
                             "-d", url])
        msg = (out + err).strip()
        if "Error" in msg or "Exception" in msg:
            die("Не удалось открыть ссылку: %s" % msg[:300])
        time.sleep(1.0)
        ok(url=url, activity=current_activity())

    if a.cmd == "dial":
        number = re.sub(r"[^\d+*#]", "", a.number)
        if not number:
            die("dial: укажите номер телефона")
        code, out, err = sh(["am", "start", "-a", "android.intent.action.DIAL",
                             "-d", "tel:" + number])
        msg = (out + err).strip()
        if "Error" in msg or "Exception" in msg:
            die("Не удалось открыть набор номера: %s" % msg[:300])
        time.sleep(1.0)
        ok(number=number, activity=current_activity(),
           note="номер набран в звонилке; чтобы позвонить, нажмите зелёную кнопку "
                "на телефоне (adb не может нажимать на MIUI)")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
