# -*- coding: utf-8 -*-
"""
phone_mcp.py — MCP-сервер (stdio), который даёт агенту инструменты phone_*.

Он не трогает adb сам, а вызывает phone.py и передаёт результат обратно в
JSON-RPC, поэтому кириллица идёт чистым UTF-8 без консольных кодировок Windows.
"""

import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PHONE_PY = os.environ.get("PHONEAGENT_PHONE_PY") or os.path.join(HERE, "phone.py")
PY = sys.executable or "python"
LOG = os.path.join(HERE, "workspace", "mcp.log")

TOOLS = [
    {
        "name": "screen",
        "description": "Показать, что сейчас на экране телефона: список текстов, "
                       "подписей и кнопок с координатами для нажатия. Всегда вызывай "
                       "перед действием и после него, чтобы проверить результат.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "tap_text",
        "description": "Найти на экране элемент по тексту/подписи (частичное совпадение, "
                       "без учёта регистра) и нажать его. Основной способ нажимать кнопки.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string",
                                    "description": "Текст кнопки, например «Wi-Fi»"}},
            "required": ["text"],
        },
    },
    {
        "name": "tap",
        "description": "Нажать в точку экрана по координатам (tap из phone_screen).",
        "inputSchema": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
        },
    },
    {
        "name": "long_press",
        "description": "Долгое нажатие в точку экрана.",
        "inputSchema": {
            "type": "object",
            "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}},
            "required": ["x", "y"],
        },
    },
    {
        "name": "swipe",
        "description": "Свайп от точки к точке (например, разблокировать или листать).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "x1": {"type": "integer"}, "y1": {"type": "integer"},
                "x2": {"type": "integer"}, "y2": {"type": "integer"},
                "ms": {"type": "integer", "description": "длительность, мс (по умолчанию 300)"},
            },
            "required": ["x1", "y1", "x2", "y2"],
        },
    },
    {
        "name": "scroll",
        "description": "Прокрутить экран.",
        "inputSchema": {
            "type": "object",
            "properties": {"direction": {"type": "string",
                                         "enum": ["up", "down", "left", "right"]}},
            "required": ["direction"],
        },
    },
    {
        "name": "key",
        "description": "Системная клавиша: back, home, enter, recents, power, wake, "
                       "volume-up, volume-down, delete.",
        "inputSchema": {
            "type": "object",
            "properties": {"name": {"type": "string"}},
            "required": ["name"],
        },
    },
    {
        "name": "type_text",
        "description": "Напечатать текст в активном поле ввода. Только латиница, цифры "
                       "и обычные символы — кириллицу adb вводить не умеет.",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "launch_app",
        "description": "Открыть приложение: пакет (com.android.settings) или имя "
                       "(settings, chrome, telegram, youtube, camera, clock...).",
        "inputSchema": {
            "type": "object",
            "properties": {"app": {"type": "string"}},
            "required": ["app"],
        },
    },
    {
        "name": "open_settings",
        "description": "Открыть раздел настроек Android без нажатий: wifi, bluetooth, "
                       "apps, display, sound, battery, storage, location, language, date, "
                       "developer, about, security, notifications, accessibility. Работает "
                       "даже если tap запрещён (ошибка INJECT_EVENTS).",
        "inputSchema": {
            "type": "object",
            "properties": {"section": {"type": "string"}},
            "required": ["section"],
        },
    },
    {
        "name": "wifi",
        "description": "Включить или выключить Wi-Fi напрямую (on/off), без нажатий по экрану.",
        "inputSchema": {
            "type": "object",
            "properties": {"state": {"type": "string", "enum": ["on", "off"]}},
            "required": ["state"],
        },
    },
    {
        "name": "open_url",
        "description": "Открыть ссылку в браузере/приложении по умолчанию (без нажатий).",
        "inputSchema": {
            "type": "object",
            "properties": {"url": {"type": "string"}},
            "required": ["url"],
        },
    },
    {
        "name": "dial",
        "description": "Открыть звонилку с набранным номером (без нажатий). Сам звонок "
                       "пользователь запускает кнопкой на телефоне.",
        "inputSchema": {
            "type": "object",
            "properties": {"number": {"type": "string"}},
            "required": ["number"],
        },
    },
    {
        "name": "apps",
        "description": "Список установленных приложений (пакеты).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "info",
        "description": "Модель, версия Android, разрешение экрана, активность, батарея.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "screenshot",
        "description": "Сделать снимок экрана (PNG) и вернуть путь к файлу.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "wait",
        "description": "Подождать, пока телефон отреагирует.",
        "inputSchema": {
            "type": "object",
            "properties": {"seconds": {"type": "number"}},
            "required": ["seconds"],
        },
    },
    {
        "name": "unlock",
        "description": "Включить экран и свайпнуть вверх (снимает простую блокировку; "
                       "PIN/график нужно вводить вручную).",
        "inputSchema": {"type": "object", "properties": {}},
    },
]

INSTRUCTIONS = (
    "Ты управляешь реальным Android-телефоном пользователя через инструменты phone_*. "
    "Начинай с phone_info и phone_screen. Нажимай кнопки через phone_tap_text, "
    "координаты бери из phone_screen. После каждого действия снова вызывай phone_screen "
    "и проверяй результат. Если на экране только иконки без текста — используй "
    "phone_screenshot. Если нажатия возвращают ошибку INJECT_EVENTS (MIUI), используй "
    "phone_open_settings, phone_wifi, phone_launch_app, phone_open_url, phone_dial и "
    "передай пользователю подсказку "
    "включить «Отладка по USB (настройки безопасности)». Не делай платежей и не меняй "
    "пароли. Отвечай по-русски кратко."
)


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("%.1f %s\n" % (time.time(), msg))
    except OSError:
        pass


def call_phone(cmd, *args):
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    argv = [PY, PHONE_PY, cmd] + [str(a) for a in args]
    try:
        p = subprocess.run(argv, capture_output=True, timeout=90, env=env,
                           stdin=subprocess.DEVNULL,
                           creationflags=0x08000000)
    except Exception as e:  # noqa: BLE001
        return False, "ошибка запуска: %s" % e
    out = p.stdout.decode("utf-8", "replace").strip()
    err = p.stderr.decode("utf-8", "replace").strip()
    try:
        data = json.loads(out.splitlines()[-1]) if out else {}
    except ValueError:
        data = {}
    if data.get("ok") is True:
        data.pop("ok", None)
        return True, data
    if data.get("ok") is False:
        return False, data.get("error", "неизвестная ошибка")
    return (p.returncode == 0), (out or err or "нет вывода")


def render_screen(d):
    nodes = d.get("nodes") or []
    w, h = (d.get("screen") or [0, 0])[:2]
    lines = ["Экран %sx%s · %s · элементов: %s" %
             (w, h, (d.get("activity") or "").split()[0], len(nodes))]
    for n in nodes:
        label = n.get("t") or n.get("d") or ""
        if not label:
            continue
        meta = []
        if n.get("c"):
            meta.append(n["c"])
        if n.get("click"):
            meta.append("кнопка")
        if n.get("d") and n.get("t"):
            meta.append("подпись: " + n["d"])
        x, y = n["tap"]
        lines.append("• %r [%s] → нажать (%d, %d)" %
                     (label, ", ".join(meta), x, y))
    return "\n".join(lines)


def tool_result(name, args):
    if name == "screen":
        okk, data = call_phone("screen")
        return okk, (render_screen(data) if okk else data)
    if name == "info":
        okk, data = call_phone("info")
        if okk and isinstance(data, dict):
            line = ("%s %s · Android %s · экран %sx%s · батарея %s · %s"
                    % (data.get("brand"), data.get("model"), data.get("android"),
                       (data.get("screen") or ["?", "?"])[0],
                       (data.get("screen") or ["?", "?"])[1],
                       data.get("battery"), data.get("activity")))
            if data.get("can_inject"):
                return True, line + "\nНажатия разрешены."
            return True, (line + "\nВНИМАНИЕ: телефон блокирует программные нажатия "
                          "(MIUI). Нажимать бесполезно — используй phone_open_settings, "
                          "phone_wifi, phone_launch_app; пользователю скажи включить "
                          "«Отладка по USB (настройки безопасности)».")
        return okk, data
    if name == "apps":
        okk, data = call_phone("apps")
        if okk:
            return True, "Установлено %s приложений:\n%s" % (
                data.get("count"), ", ".join(data.get("packages") or []))
        return okk, data
    if name == "tap":
        return call_phone("tap", args.get("x"), args.get("y"))
    if name == "long_press":
        return call_phone("long-press", args.get("x"), args.get("y"))
    if name == "tap_text":
        okk, data = call_phone("tap-text", args.get("text", ""))
        if okk:
            return True, "Нажал «%s» в точке %s. Теперь проверь экран: phone_screen." % (
                data.get("matched"), data.get("tapped"))
        return okk, data
    if name == "swipe":
        a = args
        return call_phone("swipe", a.get("x1"), a.get("y1"),
                          a.get("x2"), a.get("y2"), a.get("ms") or 300)
    if name == "scroll":
        return call_phone("scroll", args.get("direction", "down"))
    if name == "key":
        return call_phone("key", args.get("name", "back"))
    if name == "type_text":
        return call_phone("text", args.get("text", ""))
    if name == "launch_app":
        return call_phone("start", args.get("app", ""))
    if name == "open_settings":
        return call_phone("settings", args.get("section", ""))
    if name == "wifi":
        return call_phone("wifi", args.get("state", "on"))
    if name == "open_url":
        okk, data = call_phone("url", args.get("url", ""))
        if okk:
            return True, "Открыл %s (сейчас: %s)" % (data.get("url"),
                                                     data.get("activity"))
        return okk, data
    if name == "dial":
        okk, data = call_phone("dial", args.get("number", ""))
        if okk:
            return True, data.get("note") or "Номер набран в звонилке."
        return okk, data
    if name == "screenshot":
        okk, data = call_phone("screenshot")
        if okk:
            pth = data.get("path") if isinstance(data, dict) else None
            if pth:
                return True, ("Снимок сохранён: %s (можно открыть инструментом "
                              "read, если модель видит картинки)" % pth)
            return True, "Снимок сделан: %s" % data
        return okk, data
    if name == "wait":
        return call_phone("wait", args.get("seconds", 1))
    if name == "unlock":
        return call_phone("unlock")
    return False, "неизвестный инструмент: %s" % name


# ------------------------------------------------------------------ jsonrpc io

def send(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def result(id_, res):
    send({"jsonrpc": "2.0", "id": id_, "result": res})


def error(id_, code, msg):
    send({"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": msg}})


def keep_awake():
    """Не даём экрану гаснуть: иначе MIUI рвёт adb и агент «теряет» телефон."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        subprocess.run([sys.executable, PHONE_PY, "keepawake"],
                       capture_output=True, timeout=15, env=env,
                       stdin=subprocess.DEVNULL,
                       creationflags=0x08000000)
    except Exception:  # noqa: BLE001
        pass


def main():
    try:
        sys.stdin.reconfigure(encoding="utf-8", errors="replace")
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except Exception:  # noqa: BLE001
        pass
    log("started pid=%s" % os.getpid())
    keep_awake()
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        method = msg.get("method")
        id_ = msg.get("id")
        params = msg.get("params") or {}

        if method == "initialize":
            pv = params.get("protocolVersion") or "2024-11-05"
            result(id_, {
                "protocolVersion": pv,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "phone-agent", "version": "1.0"},
                "instructions": INSTRUCTIONS,
            })
        elif method in ("notifications/initialized", "notifications/cancelled"):
            continue
        elif method == "ping":
            result(id_, {})
        elif method == "tools/list":
            result(id_, {"tools": TOOLS})
        elif method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            log("call %s %s" % (name, json.dumps(args, ensure_ascii=False)[:300]))
            try:
                okk, data = tool_result(name, args)
            except Exception as e:  # noqa: BLE001
                okk, data = False, "исключение: %s" % e
            text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
            log("  -> %s %s" % (okk, text[:300].replace("\n", " | ")))
            result(id_, {"content": [{"type": "text", "text": text}],
                         "isError": not okk})
        elif method in ("resources/list", "prompts/list"):
            result(id_, {"resources": []} if method == "resources/list" else {"prompts": []})
        elif id_ is not None:
            error(id_, -32601, "method not found: %s" % method)


if __name__ == "__main__":
    main()
