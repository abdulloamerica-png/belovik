# -*- coding: utf-8 -*-
"""Создаёт значок программы и ярлык «PDF Редактор» на рабочем столе."""
import os
import subprocess
import sys

from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ICO = os.path.join(HERE, "app", "web", "icon.ico")


def make_icon():
    S = 1024                                  # рисуем крупно и уменьшаем: края гладкие
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    k = S / 64
    p = lambda *v: tuple(x * k for x in v)
    d.rounded_rectangle(p(0, 0, 64, 64), radius=15 * k, fill=(47, 79, 224))
    d.polygon(p(19, 12, 38, 12, 47, 21, 47, 52, 19, 52), fill="white")
    d.polygon(p(38, 12, 38, 21, 47, 21), fill=(185, 198, 255))
    for y, x2 in ((30, 40), (37, 35)):
        d.rounded_rectangle(p(24.5, y - 1.7, x2 + 1.5, y + 1.7), radius=1.7 * k, fill=(23, 33, 77))
    d.ellipse(p(32, 35, 50, 53), fill="white")
    d.ellipse(p(32.5, 35.5, 49.5, 52.5), outline=(47, 79, 224), width=int(3 * k))
    im = im.resize((256, 256), Image.LANCZOS)
    im.save(ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])


def make_shortcut():
    pyw = sys.executable
    if pyw.lower().endswith("python.exe"):
        pyw = pyw[:-10] + "pythonw.exe"
    target = os.path.join(HERE, "start.pyw")
    ps = (
        "$d=[Environment]::GetFolderPath('Desktop');"
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'PDF Редактор.lnk'));"
        f"$s.TargetPath='{pyw}';$s.Arguments='\"{target}\"';$s.WorkingDirectory='{HERE}';"
        f"$s.IconLocation='{ICO}';$s.Description='PDF Редактор: правка текста, подписи, печати';$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)


if __name__ == "__main__":
    make_icon()
    make_shortcut()
    print("Ярлык «PDF Редактор» создан на рабочем столе.")
