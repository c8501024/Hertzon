"""Cut a recording of record_ai_chat.py for the website:

    python site/tools/cut_ai_chat.py REC_DIR OUT --chat 1.5 --wait 6 --solve 10 [--limit 0.9]

REC_DIR holds frames/ and frames.json. Nothing is left out: waiting for the model and solver runs only play faster, and a bar
below the window shows the real time and the speed. Writes OUT.mp4 and OUT.webm (needs ffmpeg and Pillow).
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FPS, BAR = 15, 44


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rec", type=Path)
    ap.add_argument("out")
    ap.add_argument("--chat", type=float, default=1.5, help="speed while the chat or the model changes")
    ap.add_argument("--wait", type=float, default=6, help="speed while the window stands still for over 1.5 s")
    ap.add_argument("--solve", type=float, default=10, help="speed while the solver runs")
    ap.add_argument("--start", type=float, default=-3, help="seconds before the prompt is sent")
    ap.add_argument("--hold", type=float, default=4, help="seconds the last picture stays")
    ap.add_argument("--width", type=int, default=1440)
    ap.add_argument("--font", default="/usr/share/fonts/opentype/inter/Inter-SemiBold.otf")
    a = ap.parse_args()
    fr = [f for f in json.loads((a.rec / "frames.json").read_text()) if f["t"] >= a.start]
    plan = []                                    # (picture, real time, speed) of every frame of the film
    v = 0.0
    for f, g in zip(fr, fr[1:]):
        dt = g["t"] - f["t"]
        s = a.solve if f["status"] == "solving" else a.wait if dt > 1.5 or f.get("wait") else a.chat
        n = max(0, round((v + dt / s) * FPS) - round(v * FPS))
        plan += [(f["f"], f["t"] + dt * k / n, s) for k in range(n)]
        v += dt / s
    plan += [(fr[-1]["f"], fr[-1]["t"], 0)] * round(a.hold * FPS)
    first = Image.open(a.rec / "frames" / fr[0]["f"])
    w = a.width
    h = round(first.height * w / first.width) // 2 * 2
    font = ImageFont.truetype(a.font, 19)
    enc = ["-pix_fmt", "yuv420p", "-movflags", "+faststart"]
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h + BAR}",
                          "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "slow", "-crf", "25", *enc,
                          a.out + ".mp4"], stdin=subprocess.PIPE)
    last, im = None, None
    for name, t, s in plan:
        if name != last:
            im = Image.open(a.rec / "frames" / name).convert("RGB").resize((w, h), Image.LANCZOS)
            last = name
        page = Image.new("RGB", (w, h + BAR), (11, 20, 36))
        page.paste(im, (0, 0))
        d = ImageDraw.Draw(page)
        t = max(0, t)
        y = h + BAR // 2
        d.text((18, y), f"{int(t // 60)} min {int(t % 60):02d} s", font=font, fill=(242, 163, 58), anchor="lm")
        what = "finished" if not s else "solver running" if s == a.solve else "AI at work"
        d.text((150, y), what + (f"  ·  shown at {s:g}× speed" if s else ""), font=font, fill=(159, 176, 200), anchor="lm")
        p.stdin.write(page.tobytes())
    p.stdin.close()
    p.wait()
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.out + ".mp4", "-c:v", "libvpx-vp9", "-crf", "38", "-b:v", "0",
                    "-cpu-used", "3", "-row-mt", "1", a.out + ".webm"], check=True)
    print(f"{len(plan) / FPS:.1f} s for {fr[-1]['t']:.0f} s of work, {w}x{h + BAR}")


if __name__ == "__main__":
    main()
