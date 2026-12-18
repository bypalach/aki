from PIL import Image, ImageDraw
from pathlib import Path

img = Image.new("RGBA", (512, 512))
p = ImageDraw.Draw(img)
p.rounded_rectangle(
    (12, 12, 500, 500), radius=124, fill="#101116", outline="#38111b", width=8
)
p.polygon([(256, 66), (451, 428), (256, 354), (61, 428)], fill="#ff304f")
p.polygon([(256, 164), (349, 339), (256, 302), (163, 339)], fill="#101116")
p.polygon([(256, 236), (282, 288), (256, 277), (230, 288)], fill="#e8e8e8")
img.save(
    Path(__file__).with_name("aki.ico"),
    sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)],
)
