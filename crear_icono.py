"""Genera icono.ico (un caballo de ajedrez blanco sobre fondo verde) para el .exe."""
import os
import sys
from PIL import Image, ImageDraw, ImageFont

destino = sys.argv[1] if len(sys.argv) > 1 else "icono.ico"
carpeta_fuentes = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
candidatas = ["seguisym.ttf", "arialuni.ttf", "DejaVuSans.ttf"]

fuente = None
for nombre in candidatas:
    for ruta in (os.path.join(carpeta_fuentes, nombre), nombre):
        if os.path.exists(ruta):
            fuente = ImageFont.truetype(ruta, 200)
            break
    if fuente:
        break
if fuente is None:
    sys.exit(1)  # sin fuente con piezas de ajedrez: se compila sin ícono

tam = 256
img = Image.new("RGBA", (tam, tam), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([8, 8, tam - 8, tam - 8], radius=48, fill=(76, 175, 80, 255))
caballo = "\u265E"
x0, y0, x1, y1 = d.textbbox((0, 0), caballo, font=fuente)
d.text(((tam - (x1 - x0)) / 2 - x0, (tam - (y1 - y0)) / 2 - y0), caballo, font=fuente, fill="white")
img.save(destino, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
