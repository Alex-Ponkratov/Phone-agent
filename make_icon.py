# -*- coding: utf-8 -*-
"""Генерирует icon.ico и icon.png для Phone Agent."""
from PIL import Image, ImageDraw

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# тёмная скруглённая подложка
d.rounded_rectangle([8, 8, S - 8, S - 8], radius=56, fill=(20, 23, 30, 255))
# лёгкая рамка
d.rounded_rectangle([8, 8, S - 8, S - 8], radius=56, outline=(42, 48, 64, 255), width=3)

# телефон
x1, y1, x2, y2 = 78, 40, 178, 216
d.rounded_rectangle([x1, y1, x2, y2], radius=22, outline=(74, 222, 128, 255), width=9)
# динамик
d.rounded_rectangle([110, 56, 146, 62], radius=3, fill=(74, 222, 128, 255))
# экран-«агент»
d.rounded_rectangle([92, 78, 164, 176], radius=8, fill=(30, 34, 43, 255))
# искра/молния агента
d.polygon([(132, 92), (112, 134), (126, 134), (120, 164), (144, 120), (130, 120)],
          fill=(96, 165, 250, 255))
# точка home
d.ellipse([120, 188, 136, 204], fill=(74, 222, 128, 255))

img.save("icon.png")
img.save("icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("icon.png / icon.ico готовы")
