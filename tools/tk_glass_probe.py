"""Prototype of the requested Tk glass compositor (NOT wired into the app): one Canvas at (0,0) holding a Pillow
composite of wallpaper + glass panels; widgets on top get the sampled composite colour as their bg.
Purpose: show honestly how close Tk gets to macOS-style glass.  python tools/tk_glass_probe.py OUT.png"""
from __future__ import annotations

import random
import sys
import time
import tkinter as tk
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageGrab, ImageTk

W, H = 1280, 800


def photo_like(size):
    """A detailed synthetic 'photo' (many coloured shapes) so blur detail is visible, unlike flat gradients."""
    random.seed(7)
    im = Image.new("RGB", size, (30, 40, 60))
    d = ImageDraw.Draw(im)
    for _ in range(140):
        x, y, r = random.randint(0, size[0]), random.randint(0, size[1]), random.randint(20, 160)
        d.ellipse([x - r, y - r, x + r, y + r], fill=(random.randint(40, 255), random.randint(40, 200), random.randint(60, 255)))
    return im


def compose(wall, panels):
    small = wall.resize((W // 4, H // 4), Image.BILINEAR).filter(ImageFilter.GaussianBlur(12))   # ~radius 48 at 1x
    bg = small.resize((W, H), Image.BICUBIC)
    bg = ImageEnhance.Color(bg).enhance(1.25)
    lum = sum(bg.convert("L").resize((32, 18)).getdata()) / (255 * 576)
    dim = min(0.7, 0.30 + max(0, lum - 0.3) * 0.9)
    bg = Image.blend(bg, Image.new("RGB", (W, H), (0, 0, 0)), dim)
    out = bg.copy()
    S = 4
    for (x, y, w, h, r, tint) in panels:
        # shadow
        sh = Image.new("L", (W, H), 0)
        ImageDraw.Draw(sh).rounded_rectangle([x, y + 6, x + w, y + h + 6], r, fill=120)
        sh = sh.filter(ImageFilter.GaussianBlur(14))
        out = Image.composite(Image.new("RGB", (W, H), (0, 0, 0)), out, sh.point(lambda v: v // 2))
        # glass body: brightened, saturated crop + tint
        crop = ImageEnhance.Brightness(ImageEnhance.Color(bg.crop((x, y, x + w, y + h))).enhance(1.2)).enhance(1.25)
        body = Image.blend(crop, Image.new("RGB", (w, h), (28, 28, 32)), tint)
        m = Image.new("L", (w * S, h * S), 0)
        ImageDraw.Draw(m).rounded_rectangle([0, 0, w * S - 1, h * S - 1], r * S, fill=255)
        m = m.resize((w, h), Image.LANCZOS)
        out.paste(body, (x, y), m)
        # hairline border + top highlight
        ring = Image.new("RGBA", (w * S, h * S), (0, 0, 0, 0))
        dd = ImageDraw.Draw(ring)
        dd.rounded_rectangle([0, 0, w * S - 1, h * S - 1], r * S, outline=(255, 255, 255, 30), width=S)
        dd.line([(r * S, S), (w * S - r * S, S)], fill=(255, 255, 255, 22), width=S)
        out.paste(ring.resize((w, h), Image.LANCZOS), (x, y), ring.resize((w, h), Image.LANCZOS))
    return out


def avg(img, box):
    return "#%02x%02x%02x" % img.crop(box).resize((1, 1), Image.BOX).getpixel((0, 0))


def main(out_path):
    root = tk.Tk()
    root.geometry(f"{W}x{H}+20+20")
    root.attributes("-topmost", True)
    cv = tk.Canvas(root, width=W, height=H, highlightthickness=0, bd=0)
    cv.place(x=0, y=0)
    wall = photo_like((W, H))
    side = (12, 12, 280, H - 24, 22, 0.40)
    col = (304, 12, 420, H - 24, 22, 0.40)
    inset = (320, 150, 388, H - 180, 18, 0.22)
    t0 = time.time()
    comp = compose(wall, [side, col, inset])
    ms = (time.time() - t0) * 1000
    photo = ImageTk.PhotoImage(comp)
    cv.create_image(0, 0, image=photo, anchor="nw")
    # text drawn ON the canvas: no rectangles
    cv.create_text(36, 40, text="Agents", anchor="w", fill="#ebebeb", font=("Segoe UI Variable Display", 11, "bold"))
    for i, (name, sub, c) in enumerate((("Planner", "Groq · gpt-oss-120b", "#0A84FF"), ("Coder", "Ollama · gpt-oss:20b", "#BF5AF5"),
                                        ("Reviewer", "NVIDIA NIM · nemotron", "#64D2FF"))):
        y = 76 + i * 44
        cv.create_oval(36, y - 4, 44, y + 4, fill=c, outline="")
        cv.create_text(54, y - 7, text=name, anchor="w", fill="#ebebeb", font=("Segoe UI Variable Display", 10, "bold"))
        cv.create_text(54, y + 9, text=sub, anchor="w", fill="#a3a3a3", font=("Segoe UI Variable Display", 9))
    cv.create_text(328, 40, text="Coder", anchor="w", fill="#ebebeb", font=("Segoe UI Variable Display", 13, "bold"))
    cv.create_text(328, 64, text="Ollama · gpt-oss:20b   in 1,320 · out 2,065 · 24 tok/s", anchor="w", fill="#a3a3a3",
                   font=("Segoe UI Variable Display", 9))
    # filter pills drawn as canvas shapes (6% white over the composite is just a lighter sample)
    x = 328
    for k, lab in enumerate(("Pretty", "Raw", "All", "Output", "Tools", "Errors")):
        w = 10 + 7 * len(lab)
        fill = avg(comp, (x, 92, x + w, 114))
        r, g, b = (int(fill[i:i + 2], 16) for i in (1, 3, 5))
        f2 = "#%02x%02x%02x" % tuple(min(255, int(v + (255 - v) * (0.14 if k == 0 else 0.06))) for v in (r, g, b))
        cv.create_rectangle(x, 94, x + w, 114, fill=f2, outline="")
        cv.create_text(x + w / 2, 104, text=lab, fill="#ebebeb", font=("Segoe UI Variable Display", 9))
        x += w + 6
    # a REAL tk.Text log widget in the inset: its bg is the sampled average of its region
    bx = (inset[0] + 10, inset[1] + 10, inset[0] + inset[2] - 10, inset[1] + inset[3] - 10)
    txt = tk.Text(root, bd=0, highlightthickness=0, bg=avg(comp, bx), fg="#d6d6d6", font=("Cascadia Code", 9),
                  wrap="word", padx=6, pady=6)
    txt.place(x=bx[0], y=bx[1], width=bx[2] - bx[0], height=bx[3] - bx[1])
    for i in range(30):
        txt.insert("end", f"[15:20:{i:02d}] write_file style.css  ->  verified ({1200 + i * 37} chars)\n")
    root.update()
    time.sleep(0.8)
    root.update()
    x0, y0 = root.winfo_rootx(), root.winfo_rooty()
    ImageGrab.grab((x0, y0, x0 + W, y0 + H)).save(out_path)
    print(f"composite {ms:.0f} ms")
    root.destroy()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "tk_glass_probe.png")
