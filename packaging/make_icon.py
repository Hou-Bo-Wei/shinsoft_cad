"""Draws packaging/shincad.ico (an isometric cube on a rounded tile). Run with the project venv."""
from pathlib import Path

from PIL import Image, ImageDraw

S = 1024
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle((40, 40, S - 40, S - 40), radius=200, fill=(30, 41, 59, 255))
cx, cy, r = S / 2, S / 2 + 30, 330
top = (cx, cy - r)
ul, ur = (cx - r * 0.866, cy - r / 2), (cx + r * 0.866, cy - r / 2)
c = (cx, cy)
ll, lr = (cx - r * 0.866, cy + r / 2), (cx + r * 0.866, cy + r / 2)
bot = (cx, cy + r)
d.polygon([top, ur, c, ul], fill=(96, 165, 250))      # top face
d.polygon([ul, c, bot, ll], fill=(37, 99, 235))       # left face
d.polygon([c, ur, lr, bot], fill=(29, 78, 216))       # right face
for a, b in ((top, ur), (ur, lr), (lr, bot), (bot, ll), (ll, ul), (ul, top), (c, top), (c, ll), (c, lr)):
    pass
edge = (255, 255, 255)
for a, b in ((ul, c), (c, ur), (c, bot)):
    d.line([a, b], fill=edge, width=14)
d.line([top, ur, lr, bot, ll, ul, top], fill=edge, width=18, joint="curve")
d.ellipse((cx + r * 0.866 - 60, cy + r / 2 - 60, cx + r * 0.866 + 60, cy + r / 2 + 60), fill=(251, 146, 60))
out = Path(__file__).with_name("shincad.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.resize((256, 256), Image.LANCZOS).save(Path(__file__).with_name("shincad_icon.png"))
print(out)
