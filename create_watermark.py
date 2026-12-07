"""
create_watermark.py
===================
Creates a KAALDARSHAN watermark PNG with:
- Gold hourglass icon (drawn with shapes)
- "KAALDARSHAN" text in bold gold
- "PAST • PRESENT • FUTURE" tagline
- Transparent background
- Circular golden border design

Run once: python create_watermark.py
Output:  app/static/assets/watermark.png
"""

from PIL import Image, ImageDraw, ImageFont
import os, math

OUT = r"c:\Users\acer\Desktop\KAALDARSHAN AI STUDIO\app\static\assets\watermark.png"
os.makedirs(os.path.dirname(OUT), exist_ok=True)

W, H = 320, 120   # watermark canvas size
img  = Image.new("RGBA", (W, H), (0, 0, 0, 0))
draw = ImageDraw.Draw(img)

GOLD       = (212, 175, 55, 255)
GOLD_LIGHT = (255, 215, 80, 255)
DARK_GOLD  = (160, 120, 20, 255)
WHITE      = (255, 255, 255, 255)
BLACK_T    = (0, 0, 0, 180)

# ── Background pill (semi-transparent dark) ─────────────────────────────
def rounded_rect(draw, xy, radius, fill):
    x0,y0,x1,y1 = xy
    draw.rectangle([x0+radius,y0, x1-radius,y1], fill=fill)
    draw.rectangle([x0,y0+radius, x1,y1-radius], fill=fill)
    draw.ellipse([x0,y0, x0+radius*2,y0+radius*2], fill=fill)
    draw.ellipse([x1-radius*2,y0, x1,y0+radius*2], fill=fill)
    draw.ellipse([x0,y1-radius*2, x0+radius*2,y1], fill=fill)
    draw.ellipse([x1-radius*2,y1-radius*2, x1,y1], fill=fill)

rounded_rect(draw, (0, 0, W-1, H-1), 20, (0, 0, 0, 160))

# ── Outer gold ring (circle) ─────────────────────────────────────────────
cx, cy, r = 55, H//2, 42
draw.ellipse([cx-r, cy-r, cx+r, cy+r], outline=GOLD, width=3)
draw.ellipse([cx-r+4, cy-r+4, cx+r-4, cy+r-4], outline=DARK_GOLD, width=1)

# ── Hourglass (simple geometric) ─────────────────────────────────────────
hx, hy = cx, cy
# Top triangle
draw.polygon([
    (hx-14, hy-20), (hx+14, hy-20),
    (hx+6,  hy-2),  (hx-6,  hy-2)
], fill=GOLD)
# Bottom triangle
draw.polygon([
    (hx-6,  hy+2),  (hx+6,  hy+2),
    (hx+14, hy+20), (hx-14, hy+20)
], fill=GOLD)
# Sand dots in bottom
draw.ellipse([hx-4, hy+8, hx+4, hy+16], fill=GOLD_LIGHT)
# Neck
draw.rectangle([hx-2, hy-2, hx+2, hy+2], fill=WHITE)
# Top/bottom bars
draw.rectangle([hx-15, hy-22, hx+15, hy-19], fill=GOLD_LIGHT)
draw.rectangle([hx-15, hy+19, hx+15, hy+22], fill=GOLD_LIGHT)

# ── Clock marks on ring ───────────────────────────────────────────────────
for i in range(12):
    angle = math.radians(i * 30 - 90)
    inner = r - 6
    outer = r - 2
    x1 = cx + inner * math.cos(angle)
    y1 = cy + inner * math.sin(angle)
    x2 = cx + outer * math.cos(angle)
    y2 = cy + outer * math.sin(angle)
    draw.line([(x1,y1),(x2,y2)], fill=GOLD_LIGHT, width=2 if i%3==0 else 1)

# ── Text: KAALDARSHAN ─────────────────────────────────────────────────────
tx = cx + r + 12   # start X for text
ty = cy - 28

# Try system fonts
font_bold  = None
font_small = None
for font_name in ["arialbd.ttf","Arial Bold.ttf","calibrib.ttf","verdanab.ttf",
                  "C:/Windows/Fonts/arialbd.ttf","C:/Windows/Fonts/calibrib.ttf"]:
    try:
        font_bold  = ImageFont.truetype(font_name, 28)
        font_small = ImageFont.truetype(font_name.replace("b.ttf",".ttf").replace("bd.ttf",".ttf"), 11)
        break
    except Exception:
        pass

if not font_bold:
    font_bold  = ImageFont.load_default()
    font_small = ImageFont.load_default()

# Shadow
draw.text((tx+2, ty+2), "KAALDARSHAN", font=font_bold, fill=(0,0,0,200))
# Main text
draw.text((tx, ty), "KAALDARSHAN", font=font_bold, fill=GOLD_LIGHT)

# Tagline
tag_y = ty + 34
draw.text((tx+1, tag_y+1), "PAST  •  PRESENT  •  FUTURE", font=font_small, fill=(0,0,0,180))
draw.text((tx,   tag_y),   "PAST  •  PRESENT  •  FUTURE", font=font_small, fill=GOLD)

# Divider line
draw.line([(tx, tag_y-4), (tx+190, tag_y-4)], fill=DARK_GOLD, width=1)

img.save(OUT, "PNG")
print(f"Watermark saved: {OUT}")
print(f"Size: {W}x{H} px, transparent background")
