"""Turn the logo into a Windows icon: background removed, centred on a square, not stretched.

Usage: python tools/make_icon.py logo.png out.ico
"""
import sys

from PIL import Image, ImageDraw

logo = Image.open(sys.argv[1]).convert("RGBA")
# Only white connected to the corners is background, so white inside the crest stays.
for corner in ((0, 0), (logo.width - 1, 0), (0, logo.height - 1), (logo.width - 1, logo.height - 1)):
    ImageDraw.floodfill(logo, corner, (255, 255, 255, 0), thresh=40)
logo = logo.crop(logo.getchannel("A").getbbox())
side = max(logo.size)
square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
square.paste(logo, ((side - logo.width) // 2, (side - logo.height) // 2))
square.resize((256, 256), Image.LANCZOS).save(sys.argv[2], sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
