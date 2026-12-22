# -*- coding: utf-8 -*-
"""Запуск Беловика: включает сервер и открывает окно программы.

Можно перетащить PDF на ярлык: он откроется в своём окне.
Каждый документ живёт отдельно (своё окно и свой порт), поэтому один файл не вытесняет другой.
"""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, "app")
BASE = int(os.environ.get("PDFED_PORT", "17345"))
PORTS = range(BASE, BASE + 20)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def is_free(port):
    """Свободен ли адрес (мгновенно, без ожидания ответа)."""
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def hello(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hello", timeout=2) as r:
            j = json.loads(r.read())
            return j if j.get("app") == "pdf-editor" and j.get("v", 1) >= 2 else None
    except Exception:  # noqa: BLE001
        return None


def build_stamp():
    """Метка сборки (так же считает server.py): окно от прежней версии программы не подхватываем."""
    t = 0
    for root, dirs, files in os.walk(APP):
        dirs[:] = [d for d in dirs if d not in ("data", "__pycache__")]
        t = max([t] + [int(os.path.getmtime(os.path.join(root, f))) for f in files])
    return t


def find_edge():
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.exists(p):
                return p
    return None


def open_window(port):
    url = f"http://127.0.0.1:{port}/"
    edge = find_edge()
    if not edge:
        webbrowser.open(url)
        return
    # Служебная папка окна (кэш Edge) лежит вне AI, чтобы не попадать в ежедневный бэкап OneDrive.
    # Edge сам докачивает в неё сотни мегабайт «компонентов»: это отключено ключами ниже.
    profile = os.environ.get("PDFED_PROFILE") or os.path.join(
        os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "PDFEditor", "window")
    os.makedirs(profile, exist_ok=True)
    subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                      "--no-default-browser-check", "--start-maximized", "--disk-cache-size=52428800",
                      "--disable-component-update", "--disable-background-networking", "--disable-sync",
                      "--disable-features=Translate"], creationflags=NO_WINDOW)


def focus(name):
    """Показывает уже открытое окно программы с этим документом. Возвращает, нашлось ли оно."""
    import ctypes
    u = ctypes.windll.user32
    want = (name + " — " if name else "") + "Беловик"
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def each(h, _):
        n = u.GetWindowTextLengthW(ctypes.c_void_p(h))
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(ctypes.c_void_p(h), b, n + 1)
            if b.value.lstrip("● ") == want:
                found.append(h)
        return True

    u.EnumWindows(each, 0)
    for h in found[:1]:
        if u.IsIconic(ctypes.c_void_p(h)):
            u.ShowWindow(ctypes.c_void_p(h), 9)
        u.SetForegroundWindow(ctypes.c_void_p(h))
    return bool(found)


def show(port, state):
    if not focus(state.get("name") or ""):
        open_window(port)              # окно закрыто, а программа (и документ) ещё живы


def main():
    path = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]) else None
    free, live = None, []
    for port in PORTS:
        if is_free(port):
            free = free or port
            continue
        st = hello(port)
        if st:
            live.append((port, st))
    if path:
        for port, st in live:
            if st.get("open") and (st.get("src") or "").lower() == path.lower():
                return show(port, st)  # этот файл уже открыт: показываем его окно
    else:
        for port, st in live:
            if not st.get("open") and st.get("build") == build_stamp():
                return show(port, st)  # пустое окно уже есть
    if not free:
        return None
    exe = sys.executable
    if exe.lower().endswith("python.exe"):
        w = exe[:-10] + "pythonw.exe"
        if os.path.exists(w):
            exe = w
    cmd = [exe, os.path.join(APP, "server.py"), "--port", str(free)] + ([path] if path else [])
    subprocess.Popen(cmd, cwd=APP, creationflags=NO_WINDOW)
    for _ in range(120):
        time.sleep(0.15)
        if not is_free(free) and hello(free):
            break
    open_window(free)


if __name__ == "__main__":
    main()
