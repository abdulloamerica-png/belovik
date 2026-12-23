# -*- coding: utf-8 -*-
"""Собирает установщик Беловика: один файл, который скачал, щёлкнул два раза, и программа открылась.

Результат:
  dist/Belovik.exe    установщик, его и отправляем (Telegram, Google Диск, флешка, GitHub)
  dist/Belovik/       папка, из которой он собран: свой Python с библиотеками и программа

Нужен Inno Setup 6 (бесплатный): winget install JRSoftware.InnoSetup
Папка dist не попадает в бэкап OneDrive (backup.ps1 пропускает папки dist).
Запуск: python build_portable.py
"""
import os
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DIST = os.path.join(HERE, "dist")
OUT = os.path.join(DIST, "Belovik")
PY = os.path.dirname(sys.executable)
SITE = os.path.join(PY, "Lib", "site-packages")

# библиотеки, которые программа реально использует (без лишнего: onnxruntime и т.п. не нужны)
PACKAGES = ["pymupdf", "fitz", "PIL", "numpy", "numpy.libs", "pdf2docx", "docx", "lxml", "cv2",
            "fontTools", "fire", "termcolor", "networkx"]
SINGLE_FILES = ["typing_extensions.py"]
DISTINFO = ("pymupdf-", "pillow-", "numpy-", "pdf2docx-", "python_docx-", "lxml-", "opencv_python_headless-",
            "fonttools-", "fire-", "termcolor-", "networkx-", "typing_extensions-")
ROOT_FILES = ["python.exe", "pythonw.exe", "python3.dll", f"python{sys.version_info.major}{sys.version_info.minor}.dll",
              "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"]
VERSION = "3.2"
STDLIB_SKIP = {"site-packages", "test", "idlelib", "turtledemo", "ensurepip", "lib2to3", "__pycache__"}

# чего в установщике быть не должно: видео в OpenCV, модели разметки PyMuPDF (без onnxruntime не работают), чужие тесты
EXTRA_SKIP = {"cv2": ("opencv_videoio_ffmpeg*.dll",), "pymupdf": ("onnx",), "networkx": ("tests",), "fontTools": ("tests",)}


def find_iscc():
    for base in (os.environ.get("LOCALAPPDATA", "") + r"\Programs", os.environ.get("ProgramFiles(x86)", ""), os.environ.get("ProgramFiles", "")):
        p = os.path.join(base, "Inno Setup 6", "ISCC.exe")
        if os.path.exists(p):
            return p
    sys.exit("Нет Inno Setup 6. Поставьте: winget install JRSoftware.InnoSetup")


def wizard_image(path):
    """Значок в углу окна установки (на белом)."""
    from PIL import Image
    ico = Image.open(os.path.join(HERE, "app", "web", "icon.ico")).convert("RGBA").resize((130, 130), Image.LANCZOS)
    im = Image.new("RGB", (138, 140), "white")
    im.paste(ico, (4, 5), ico)
    im.save(path)


def copytree(src, dst, skip=("__pycache__",)):   # __pycache__ хранит пути этого компьютера
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*skip), dirs_exist_ok=True)


def size_mb(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
    return total / 1048576


def build_folder():
    if os.path.exists(OUT):
        # старую сборку не удаляем, а переименовываем (правило: ничего не удалять)
        os.replace(OUT, OUT + time.strftime("_old_%Y%m%d_%H%M%S"))
    os.makedirs(OUT)
    pyd = os.path.join(OUT, "python")
    os.makedirs(pyd)
    print("1/5 Python…")
    for f in ROOT_FILES:
        if os.path.exists(os.path.join(PY, f)):
            shutil.copy2(os.path.join(PY, f), pyd)
    copytree(os.path.join(PY, "DLLs"), os.path.join(pyd, "DLLs"))
    if os.path.isdir(os.path.join(PY, "tcl")):
        copytree(os.path.join(PY, "tcl"), os.path.join(pyd, "tcl"))
    lib_src, lib_dst = os.path.join(PY, "Lib"), os.path.join(pyd, "Lib")
    os.makedirs(lib_dst)
    for name in os.listdir(lib_src):
        if name in STDLIB_SKIP:
            continue
        s, d = os.path.join(lib_src, name), os.path.join(lib_dst, name)
        copytree(s, d) if os.path.isdir(s) else shutil.copy2(s, d)
    print("2/5 библиотеки…")
    site_dst = os.path.join(lib_dst, "site-packages")
    os.makedirs(site_dst)
    for p in PACKAGES:
        copytree(os.path.join(SITE, p), os.path.join(site_dst, p), ("__pycache__",) + EXTRA_SKIP.get(p, ()))
    for f in SINGLE_FILES:
        shutil.copy2(os.path.join(SITE, f), site_dst)
    for name in os.listdir(SITE):
        if name.endswith(".dist-info") and name.lower().startswith(DISTINFO):
            copytree(os.path.join(SITE, name), os.path.join(site_dst, name))
    # Готовый байт-код: программа быстрее открывается в первый раз. Пути этого компьютера из него вырезаны (-s).
    # unchecked-hash: распаковка меняет время файлов, и обычный байт-код считался бы устаревшим.
    subprocess.run([os.path.join(pyd, "python.exe"), "-I", "-B", "-m", "compileall", "-f", "-q", "-j", "0", "-s", OUT,
                    "--invalidation-mode", "unchecked-hash", lib_dst], stdout=subprocess.DEVNULL)
    print("3/5 программа…")
    app_dst = os.path.join(OUT, "app")
    os.makedirs(os.path.join(app_dst, "data", "signatures"))
    for name in os.listdir(os.path.join(HERE, "app")):
        if name.endswith(".py"):                  # server.py, surgeon.py и всё, что появится потом
            shutil.copy2(os.path.join(HERE, "app", name), app_dst)
    shutil.copy2(os.path.join(HERE, "app", "office.ps1"), app_dst)
    copytree(os.path.join(HERE, "app", "web"), os.path.join(app_dst, "web"))
    copytree(os.path.join(HERE, "app", "tessdata"), os.path.join(app_dst, "tessdata"))      # языки для чтения сканов
    shutil.copy2(os.path.join(HERE, "start.pyw"), OUT)
    with open(os.path.join(app_dst, "version.txt"), "w", encoding="ascii") as f:
        f.write(VERSION)
    for lic in ("LICENSE", "README.md"):
        if os.path.exists(os.path.join(HERE, lic)):
            shutil.copy2(os.path.join(HERE, lic), OUT)
    print(f"   папка: {size_mb(OUT):.0f} МБ")


def main():
    t0, iscc = time.time(), find_iscc()
    if "--exe" not in sys.argv:            # --exe: папка уже собрана, менялся только сам установщик
        build_folder()
    print("4/5 установщик…")
    exe = os.path.join(DIST, "Belovik.exe")
    if os.path.exists(exe):
        os.replace(exe, exe[:-4] + time.strftime("_old_%Y%m%d_%H%M%S.exe"))
    wizard_image(os.path.join(DIST, "wizard.bmp"))
    subprocess.run([iscc, "/Q", f"/DAppVersion={VERSION}", os.path.join(HERE, "installer.iss")], check=True)
    print(f"5/5 готово за {time.time() - t0:.0f} с. Установщик: {exe} ({os.path.getsize(exe) / 1048576:.0f} МБ)")


if __name__ == "__main__":
    main()
