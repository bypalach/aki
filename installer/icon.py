from PIL import Image, ImageDraw
from pathlib import Path

img = Image.new("RGBA", (512, 512))
p = ImageDraw.Draw(img)
p.rounded_rectangle(
    (12, 12, 500, 500), radius=124, fill="#17141f", outline="#372738", width=8
)
p.line(
    [(256, 56), (440, 446), (256, 329), (72, 446), (256, 56)],
    fill="#ee9bbb",
    width=23,
    joint="curve",
)
p.line([(256, 56), (256, 329)], fill="#ee9bbb", width=17)
img.save(
    Path(__file__).with_name("aki.ico"),
    sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)],
)
