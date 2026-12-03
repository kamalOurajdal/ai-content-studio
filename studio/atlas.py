"""Offline FFmpeg atlas template for hosts without Chromium/Remotion.

Generate the Earth, lunar terrain and stars locally. FFmpeg moves each layer at
frame rate and burns the same caption timing used by the Remotion template.
"""

import math
import random
import struct
import subprocess
import tempfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from .media import binary, ff


def png(path, width, height, rgba):
    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\0" + rgba[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 6))
        + chunk(b"IEND", b"")
    )


def sphere(path, kind, seed, n=520):
    rng = random.Random(seed)
    heights = [0.0] * (n * n)
    if kind == "moon":
        for _ in range(1900):
            cx, cy = rng.randrange(n), rng.randrange(n)
            radius = min(n // 8, 2 + int(rng.paretovariate(1.7) * 2))
            for y in range(max(0, cy - radius - 2), min(n, cy + radius + 3)):
                for x in range(max(0, cx - radius - 2), min(n, cx + radius + 3)):
                    r = math.hypot(x - cx, y - cy) / radius
                    if r <= 1.14:
                        heights[y * n + x] += (
                            -0.12 * (1 - r * r) if r <= 0.83 else 0.12 * (1 - abs(r - 0.96) / 0.18)
                        ) + 0.15 * (cy - y) / radius
    pixels = bytearray(n * n * 4)
    for y in range(n):
        v = (y + 0.5 - n / 2) / (n / 2 - 2)
        for x in range(n):
            u = (x + 0.5 - n / 2) / (n / 2 - 2)
            if u * u + v * v >= 1:
                continue
            z = math.sqrt(1 - u * u - v * v)
            light = max(0.055, (-0.62 * u - 0.4 * v + 0.65 * z))
            a = math.atan2(u, z)
            terrain = (
                math.sin(8 * a + 3 * math.sin(v * 7))
                + math.cos(v * 15 - a * 4)
                + 0.52 * math.sin(27 * v + a * 10)
                + 0.22 * math.cos(73 * a + v * 45)
            )
            if kind == "moon":
                alb = 0.76 + 0.085 * terrain + heights[y * n + x] + rng.uniform(-0.045, 0.045)
                rgb = [int(c * alb * (0.10 + 0.88 * light**0.75)) for c in [245, 230, 204]]
            else:
                land = terrain > 0.48
                col = (85, 154, 133) if land else (42, 88, 144)
                cloud = max(0, math.sin(a * 10 + v * 35 + terrain) * 0.8 + 0.25 * terrain - 0.43)
                col = [c + (216 - c) * cloud for c in col]
                rgb = [
                    int(c * (0.15 + 0.85 * light**0.6) + k * (1 - z) ** 4) for c, k in zip(col, [12, 26, 44])
                ]
            i = (y * n + x) * 4
            pixels[i : i + 4] = bytes([*(max(0, min(255, c)) for c in rgb), 255])
    png(path, n, n, pixels)


def background(path, scene, index, total, lunar):
    root = ET.Element(
        "svg", xmlns="http://www.w3.org/2000/svg", width="1080", height="1920", viewBox="0 0 1080 1920"
    )

    def el(kind, **attrs):
        return ET.SubElement(root, kind, {k.replace("_", "-"): str(v) for k, v in attrs.items()})

    def label(x, y, text, size=30, fill="#a7c1ce", font="DejaVu Sans", weight="normal", spacing=0):
        el(
            "text",
            x=x,
            y=y,
            font_family=font,
            font_weight=weight,
            font_size=size,
            fill=fill,
            letter_spacing=spacing,
        ).text = text

    el("rect", width=1080, height=1920, fill="#0a1421")
    rng = random.Random(scene["seed"])
    for _ in range(300):
        x, y = rng.randrange(1080), rng.randrange(1920)
        el(
            "circle",
            cx=x,
            cy=y,
            r=rng.choice([0.8, 1, 1, 1.4, 2.1]),
            fill="#dce2d9",
            opacity=rng.uniform(0.25, 0.85),
        )
    for radius in [235, 330, 440, 575, 740]:
        el("circle", cx=540, cy=900, r=radius, fill="none", stroke="#243748", stroke_width=1.3, opacity=".8")
    for i in range(120):
        a = 2 * math.pi * i / 120
        tick = 15 if i % 5 == 0 else 6
        el(
            "line",
            x1=540 + 431 * math.cos(a),
            y1=900 + 431 * math.sin(a),
            x2=540 + (431 + tick) * math.cos(a),
            y2=900 + (431 + tick) * math.sin(a),
            stroke="#557080",
            stroke_width=2 if i % 5 == 0 else 1,
        )
    el("line", x1=72, y1=115, x2=1008, y2=115, stroke="#59727c", stroke_width=2)
    el("circle", cx=90, cy=80, r=10, fill="#e0ac65")
    label(120, 91, "THE OBSERVATORY" if lunar else "NIGHT ARCHIVE", 30, "#e1e3da", weight="bold", spacing=4)
    label(820, 91, f"PLATE  {index + 1:02d}", 25, "#b5c7cd", font="DejaVu Sans Mono")
    label(76, 252, "LUNAR MOTION" if lunar else "FICTIONAL VIGNETTE", 27, "#e4af70", spacing=5)
    title = scene["title"]
    lines = []
    for w in title.split():
        if not lines or len(lines[-1]) + len(w) > 21:
            lines.append(w)
        else:
            lines[-1] += " " + w
    for i, line in enumerate(lines[:2]):
        label(72, 354 + i * 87, line, 79, "#f1eee4", font="DejaVu Serif")
    label(
        75,
        1310,
        ["REFERENCE FRAME", "PATH OF TRAVEL", "ROTATION", "PERIOD", "SOLAR LIGHT", "OBSERVATION"][index % 6],
        26,
        spacing=3,
    )
    el("line", x1=75, y1=1338, x2=1005, y2=1338, stroke="#637680", stroke_width=2)
    for n in range(total):
        el(
            "rect",
            x=75 + n * (930 / total),
            y=1765,
            width=930 / total - 8,
            height=5,
            fill="#e7b574" if n <= index else "#30434e",
        )
    path.write_bytes(ET.tostring(root, encoding="utf-8"))


def ass_time(frame, fps):
    ms = round(frame * 100 / fps)
    return f"{ms // 360000}:{ms // 6000 % 60:02}:{ms // 100 % 60:02}.{ms % 100:02}"


def subtitle_file(path, spec):
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,DejaVu Sans,64,&H00F4F3E8,&H000000FF,&H0020150B,&H8020150B,-1,0,0,0,100,100,0,0,1,3,0,2,108,108,320,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    for cue in spec["captions"]:
        safe = cue["text"].replace("\\", "＼").replace("{", "(").replace("}", ")").replace("\n", " ")
        header += f"Dialogue: 0,{ass_time(cue['startFrame'], spec['fps'])},{ass_time(cue['endFrame'], spec['fps'])},Caption,,0,0,0,,{safe}\n"
    path.write_text(header)


def render_atlas(directory, spec, visual):
    w, h, fps = spec["width"], spec["height"], spec["fps"]
    lunar = "moon" in spec["title"].lower() or "lunar" in spec["title"].lower()
    with tempfile.TemporaryDirectory(dir=directory) as tmp:
        d = Path(tmp)
        sphere(d / "moon.png", "moon", 113)
        sphere(d / "earth.png", "earth", 45)
        pieces = []
        for i, s in enumerate(spec["scenes"]):
            if "clip" in s:
                piece = d / f"part-{i}.mp4"
                ff(
                    "-loglevel",
                    "error",
                    "-stream_loop",
                    "-1",
                    "-i",
                    directory / "shots" / s["clip"],
                    "-vf",
                    f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,fps={fps}",
                    "-frames:v",
                    s["durationFrames"],
                    "-an",
                    "-threads",
                    "3",
                    "-preset",
                    "veryfast",
                    "-c:v",
                    "libx264",
                    piece,
                )
                pieces.append(piece)
                continue
            background(d / "plate.svg", s, i, len(spec["scenes"]), lunar)
            dur = s["durationFrames"] / fps
            small = [0.56, 0.21, 0.30, 0.23, 0.66, 0.47][i % 6]
            big = [0.12, 0.38, 0.30, 0.44, 0.15, 0.22][i % 6]
            phase = i * 0.9 + (s["seed"] % 61) / 60
            # Distinct viewpoints display the moving satellite relative to the planet.
            move = f"{w}*(0.5+{0.30 if small < 0.4 else 0.10}*cos(2*PI*t/{dur * 1.8}+{phase}))-w/2"
            lift = f"{h}*(0.46+0.075*sin(2*PI*t/{dur * 1.8}+{phase}))-h/2"
            graph = f"[0:v]scale={w}:{h},setsar=1,loop=-1:1:0,setpts=N/({fps}*TB)[sky];[1:v]scale={round(w * big)}:-1[planet];[2:v]scale={round(w * small)}:-1[sat];[sky][planet]overlay=x=(W-w)/2:y=H*0.46-h/2[base];[base][sat]overlay=x='{move}':y='{lift}',format=yuv420p"
            piece = d / f"part-{i}.mp4"
            ff(
                "-loglevel",
                "error",
                "-filter_complex_threads",
                "2",
                "-framerate",
                fps,
                "-i",
                d / "plate.svg",
                "-framerate",
                fps,
                "-i",
                d / "earth.png",
                "-framerate",
                fps,
                "-i",
                d / "moon.png",
                "-filter_complex",
                graph,
                "-frames:v",
                s["durationFrames"],
                "-c:v",
                "libx264",
                "-threads",
                "4",
                "-preset",
                "veryfast",
                "-crf",
                "17",
                piece,
                timeout=600,
            )
            pieces.append(piece)
        (d / "parts.txt").write_text("".join(f"file '{p.name}'\n" for p in pieces))
        subtitle_file(d / "captions.ass", spec)
        # Filter uses a fixed filename in the private scratch directory.
        subprocess.run(
            [
                binary("ffmpeg"),
                "-nostdin",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "concat",
                "-safe",
                "1",
                "-i",
                "parts.txt",
                "-vf",
                "ass=captions.ass",
                "-c:v",
                "libx264",
                "-threads",
                "4",
                "-preset",
                "veryfast",
                "-crf",
                "18",
                "-pix_fmt",
                "yuv420p",
                "-an",
                str(visual.resolve()),
            ],
            cwd=d,
            check=True,
            timeout=900,
        )
