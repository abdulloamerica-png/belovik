# -*- coding: utf-8 -*-
"""Собирает ПЕРЕНОСНУЮ версию Беловика для других компьютеров.

Результат:
  dist/Belovik/       папка: распаковал и запустил, ничего ставить не нужно
  dist/Belovik.zip    тот же архив, чтобы отправить (Telegram, Google Диск, флешка)

Внутри: свой Python с нужными библиотеками, программа, запуск, создание ярлыка, инструкция.
Папка dist не попадает в бэкап OneDrive (backup.ps1 пропускает папки dist).
Запуск: python build_portable.py
"""
import os
import shutil
import subprocess
import sys
import time
import zipfile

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
STDLIB_SKIP = {"site-packages", "test", "idlelib", "turtledemo", "ensurepip", "lib2to3", "__pycache__"}

LAUNCH_CMD = '@echo off\r\nstart "" "%~dp0python\\pythonw.exe" "%~dp0start.pyw" %*\r\n'
SHORTCUT_CMD = ('@echo off\r\npowershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\\make_shortcut.ps1"\r\n'
                'pause\r\n')
INSTALL_CMD = ('@echo off\r\nif not exist "%~dp0python\\pythonw.exe" (\r\necho Extract the whole archive first: right click, Extract all.\r\n'
               'pause\r\nexit /b\r\n)\r\npowershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\\install.ps1"\r\n')
INSTALL_PS1 = r"""# Ставит программу в папку пользователя (права администратора не нужны). Повторный запуск обновляет,
# подписи, печати и список недавних файлов при этом сохраняются.
$ErrorActionPreference = 'Stop'
$from = Split-Path -Parent $PSScriptRoot
$to = if ($env:PDFED_INSTALL_TO) { $env:PDFED_INSTALL_TO } else { Join-Path $env:LOCALAPPDATA 'Programs\Belovik' }
Write-Host 'Устанавливаю Беловик, это займёт до минуты...'
$busy = Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($to) }
if ($busy) { Write-Host 'Программа сейчас открыта. Сохраните документы, закройте её окна и запустите установку ещё раз.' -ForegroundColor Yellow; Read-Host 'Нажмите Enter'; exit 1 }
robocopy $from $to /E /XD (Join-Path $from 'app\data') /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null
if ($LASTEXITCODE -ge 8) { Write-Host 'Не получилось скопировать файлы. Проверьте свободное место (нужно 450 МБ).' -ForegroundColor Red; Read-Host 'Нажмите Enter'; exit 1 }
# раньше программа называлась «PDF Редактор»: забираем подписи и печати из её папки, саму папку не трогаем
$old = Join-Path (Split-Path -Parent $to) 'PDF-Redaktor\app\data'
if ((Test-Path $old) -and -not (Test-Path (Join-Path $to 'app\data'))) { robocopy $old (Join-Path $to 'app\data') /E /R:1 /W:1 /NFL /NDL /NJH /NJS /NP | Out-Null }
New-Item -ItemType Directory -Force (Join-Path $to 'app\data\signatures') | Out-Null
$places = if ($env:PDFED_INSTALL_TO) { @($to) } else { @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs')) }
foreach ($p in $places) {
    $s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $p 'Беловик.lnk'))
    $s.TargetPath = Join-Path $to 'python\pythonw.exe'
    $s.Arguments = '"' + (Join-Path $to 'start.pyw') + '"'
    $s.WorkingDirectory = $to
    $s.IconLocation = Join-Path $to 'app\web\icon.ico'
    $s.Description = 'Беловик, редактор PDF'
    $s.Save()
}
Write-Host 'Готово. Ярлык «Беловик» на рабочем столе. Распакованную папку и архив можно удалить.' -ForegroundColor Green
if (-not $env:PDFED_INSTALL_TO) { Start-Process (Join-Path $to 'python\pythonw.exe') -ArgumentList ('"' + (Join-Path $to 'start.pyw') + '"'); Start-Sleep 3 }
"""
SHORTCUT_PS1 = r"""$here = Split-Path -Parent $PSScriptRoot
$desk = [Environment]::GetFolderPath('Desktop')
$s = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desk 'Беловик.lnk'))
$s.TargetPath = Join-Path $here 'python\pythonw.exe'
$s.Arguments = '"' + (Join-Path $here 'start.pyw') + '"'
$s.WorkingDirectory = $here
$s.IconLocation = Join-Path $here 'app\web\icon.ico'
$s.Description = 'Беловик, редактор PDF: правка текста, подписи, печати'
$s.Save()
Write-Host 'Готово: ярлык «Беловик» создан на рабочем столе.'
"""
README = """БЕЛОВИК, редактор PDF. Как установить
=====================================

Интернет и права администратора не нужны.

Шаг 1. Нажмите правой кнопкой мыши на архив Belovik.zip и выберите «Извлечь всё».
Шаг 2. Откройте распакованную папку и дважды щёлкните «Установить».
Шаг 3. Если Windows покажет синее окно «Windows защитила ваш компьютер»,
        нажмите «Подробнее», затем «Выполнить в любом случае».
Шаг 4. Программа откроется сама. Дальше запускайте её ярлыком «Беловик» на рабочем столе.

Обновление: точно так же. Ваши подписи и печати сохранятся.

Что нужно: Windows 10 или 11. Microsoft Office нужен, только чтобы открывать файлы Word и Excel.

Как пользоваться: кнопка «?» в правом верхнем углу программы.
Удалить: удалите ярлык и папку %LOCALAPPDATA%\\Programs\\Belovik
"""


def copytree(src, dst, skip=("__pycache__",)):   # __pycache__ хранит пути этого компьютера
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*skip), dirs_exist_ok=True)


def size_mb(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            total += os.path.getsize(os.path.join(root, f))
    return total / 1048576


def main():
    t0 = time.time()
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
        copytree(os.path.join(SITE, p), os.path.join(site_dst, p))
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
    with open(os.path.join(app_dst, "make_shortcut.ps1"), "w", encoding="utf-8-sig") as f:
        f.write(SHORTCUT_PS1)
    with open(os.path.join(OUT, "Беловик.cmd"), "w", encoding="ascii", newline="") as f:
        f.write(LAUNCH_CMD)
    with open(os.path.join(OUT, "Установить.cmd"), "w", encoding="ascii", newline="") as f:
        f.write(INSTALL_CMD)
    with open(os.path.join(app_dst, "install.ps1"), "w", encoding="utf-8-sig") as f:
        f.write(INSTALL_PS1)
    for lic in ("LICENSE", "README.md"):
        if os.path.exists(os.path.join(HERE, lic)):
            shutil.copy2(os.path.join(HERE, lic), OUT)
    with open(os.path.join(OUT, "Прочитай меня.txt"), "w", encoding="utf-8-sig") as f:
        f.write(README)
    print(f"   папка: {size_mb(OUT):.0f} МБ")
    print("4/5 архив zip…")
    zpath = os.path.join(DIST, "Belovik.zip")
    if os.path.exists(zpath):
        os.replace(zpath, zpath[:-4] + time.strftime("_old_%Y%m%d_%H%M%S.zip"))
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _, files in os.walk(OUT):
            for f in files:
                full = os.path.join(root, f)
                z.write(full, os.path.join("Belovik", os.path.relpath(full, OUT)))
    print(f"5/5 готово за {time.time() - t0:.0f} с. Архив: {zpath} ({os.path.getsize(zpath) / 1048576:.0f} МБ)")


if __name__ == "__main__":
    main()
