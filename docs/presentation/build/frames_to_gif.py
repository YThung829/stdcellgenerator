"""Assemble PNG frames into a looping GIF (one shared palette, duplicate frames merged).

    python frames_to_gif.py <frames_dir> <out.gif> [fps=10] [width=960] [start_s=0]

start_s rotates the loop so the first frame (the still that README previews and
PowerPoint thumbnails show) is a fully drawn one.
"""
import sys
from pathlib import Path

from PIL import Image, ImageChops

src, out = Path(sys.argv[1]), Path(sys.argv[2])
fps = float(sys.argv[3]) if len(sys.argv) > 3 else 10
width = int(sys.argv[4]) if len(sys.argv) > 4 else 960
files = sorted(src.glob("f*.png"))
start = round(float(sys.argv[5]) * fps) if len(sys.argv) > 5 else 0
files = files[start:] + files[:start]
frames = []
for f in files:
    im = Image.open(f).convert("RGB")
    if im.width != width:
        im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
    frames.append(im)
# One palette for all frames, from a strip of samples, so colours do not flicker.
N = 8
idxs = list(range(0, len(frames), max(1, len(frames) // N)))[:N]
sample = Image.new("RGB", (width, frames[0].height * len(idxs)))
for i, idx in enumerate(idxs):
    sample.paste(frames[idx], (0, i * frames[0].height))
pal = sample.quantize(colors=255, method=Image.Quantize.MEDIANCUT)
step = round(1000 / fps)
merged, durs = [frames[0].quantize(palette=pal, dither=Image.Dither.NONE)], [step]
for prev, cur in zip(frames, frames[1:]):
    if ImageChops.difference(prev, cur).getbbox() is None:
        durs[-1] += step
    else:
        merged.append(cur.quantize(palette=pal, dither=Image.Dither.NONE))
        durs.append(step)
merged[0].save(out, save_all=True, append_images=merged[1:], duration=durs, loop=0, optimize=True,
               disposal=1)
print(f"{out}: {len(merged)} frames, {out.stat().st_size / 1e6:.2f} MB")
