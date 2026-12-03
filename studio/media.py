"""Local narration, aligned captions, Remotion composition and broadcast mix."""

import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import wave
from pathlib import Path
from .config import ROOT, settings
from .db import digest
from .storage import put_json, sha


def binary(name):
    found = shutil.which(name)
    if found:
        return found
    local = ROOT / ".tools/usr/bin" / name
    if local.is_file():
        return str(local)
    raise RuntimeError(f"Install {name} and add it to PATH")


def command(args, *, timeout=300, stdin=None):
    completed = subprocess.run(args, input=stdin, capture_output=True, text=True, timeout=timeout)
    if completed.returncode:
        message = completed.stderr.strip().splitlines()
        raise RuntimeError(
            f"{Path(args[0]).name} exited {completed.returncode}: {' '.join(message[-3:])[:550]}"
        )
    return completed


def ff(*args, timeout=300):
    return command([binary("ffmpeg"), "-nostdin", "-hide_banner", "-y", *map(str, args)], timeout=timeout)


def probe(path):
    return json.loads(
        command(
            [binary("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]
        ).stdout
    )


def clip(text):
    cache = settings().data / "cache" / "flite-slt-v1" / digest(text)
    if not (cache / "words.json").exists():
        cache.parent.mkdir(exist_ok=True, parents=True)
        with tempfile.TemporaryDirectory(dir=cache.parent) as scratch:
            part = Path(scratch)
            words = json.loads(
                command([sys.executable, "-m", "studio.flite", str(part / "clip.wav")], stdin=text).stdout
            )
            if not words:
                raise ValueError("Narration contains no pronounceable words")
            put_json(part / "words.json", words)
            try:
                part.rename(cache)
            except OSError:
                if not (cache / "words.json").is_file():
                    raise
    return cache


def audio(directory, scenes, target_seconds, clips=None):
    clips = clips or [clip(s["narration"]) for s in scenes]
    lengths = []
    for c in clips:
        with wave.open(str(c / "clip.wav")) as w:
            lengths.append(w.getnframes() / w.getframerate())
    # Fit the measured speech to the requested duration inside intelligible speed limits.
    tempo = max(0.82, min(1.22, sum(lengths) / (target_seconds - 0.24 * len(clips))))
    timeline = []
    words = []
    position = 0
    with wave.open(str(directory / "narration.wav"), "wb") as narration:
        narration.setparams((1, 2, 48000, 0, "NONE", "not compressed"))
        for i, (scene, c) in enumerate(zip(scenes, clips, strict=True)):
            wav = directory / "voice-part.wav"
            ff(
                "-loglevel",
                "error",
                "-i",
                c / "clip.wav",
                "-af",
                f"atempo={tempo}",
                "-ar",
                "48000",
                "-ac",
                "1",
                wav,
            )
            with wave.open(str(wav)) as w:
                frames = w.getnframes()
                samples = w.readframes(frames)
            length = math.ceil((frames / 48000 + 0.24) * 30)
            narration.writeframesraw(samples + b"\0" * (2 * (length * 1600 - frames)))
            raw = json.loads((c / "words.json").read_text())
            printed = scene["narration"].split()
            for j, item in enumerate(raw):
                words.append(
                    {
                        "text": printed[j] if len(printed) == len(raw) else item["text"],
                        "start": round(position / 30 + min(item["start"] / tempo, frames / 48000), 4),
                        "end": round(position / 30 + min(item["end"] / tempo, frames / 48000), 4),
                        "scene": scene["id"],
                    }
                )
            timeline.append({**scene, "startFrame": position, "durationFrames": length})
            position += length
    (directory / "voice-part.wav").unlink(missing_ok=True)
    put_json(directory / "words.json", words)
    put_json(directory / "timeline.json", timeline)


def timestamp(seconds, separator):
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{(ms // 60000) % 60:02}:{(ms // 1000) % 60:02}{separator}{ms % 1000:03}"


def captions(directory, project):
    words = json.loads((directory / "words.json").read_text())
    scenes = json.loads((directory / "timeline.json").read_text())
    for scene in scenes:
        if (directory / "shots" / (scene["id"] + ".mp4")).is_file():
            scene["clip"] = scene["id"] + ".mp4"
    cues = []
    group = []
    for index, w in enumerate(words):
        group.append(w)
        end = index + 1 == len(words) or words[index + 1]["scene"] != w["scene"]
        if (
            end
            or len(group) >= 5
            or len(" ".join(v["text"] for v in group)) >= 26
            or re.search(r"[,.!?;:]$", w["text"])
        ):
            cues.append((group[0]["start"], group[-1]["end"], " ".join(v["text"] for v in group)))
            group = []
    for ext, sep, head in [("srt", ",", ""), ("vtt", ".", "WEBVTT\n\n")]:
        (directory / f"captions.{ext}").write_text(
            head
            + "".join(
                f"{i}\n{timestamp(a, sep)} --> {timestamp(b, sep)}\n{t}\n\n"
                for i, (a, b, t) in enumerate(cues, 1)
            )
        )
    height = int(os.getenv("RENDER_HEIGHT", "1920"))
    if height not in (640, 960, 1280, 1920):
        raise ValueError("Invalid render height")
    spec = {
        "schemaVersion": 1,
        "title": project["title"],
        "fps": 30,
        "width": height * 9 // 16,
        "height": height,
        "scenes": scenes,
        "captions": [
            {"text": t, "startFrame": int(a * 30), "endFrame": max(int(a * 30) + 1, round(b * 30))}
            for a, b, t in cues
        ],
    }
    plan_path = directory / "media-plan.json"
    style = (
        json.loads(plan_path.read_text()).get("profile", {}).get("caption_style", "phrase")
        if plan_path.is_file()
        else "phrase"
    )
    spec["captionStyle"] = style
    if style != "phrase":
        spec["words"] = [
            {
                "text": w["text"],
                "startFrame": int(w["start"] * 30),
                "endFrame": max(int(w["start"] * 30) + 1, round(w["end"] * 30)),
            }
            for w in words
        ]
    put_json(directory / "composition.json", spec)


def render(directory):
    spec = json.loads((directory / "composition.json").read_text())
    duration = sum(s["durationFrames"] for s in spec["scenes"]) / spec["fps"]
    visual = directory / "visual.mp4"
    if not visual.is_file():
        backend = os.getenv("VIDEO_RENDERER", "remotion")
        if backend == "ffmpeg":
            from .atlas import render_atlas

            render_atlas(directory, spec, directory / "visual-tmp.mp4")
        elif backend == "remotion":
            command(
                [
                    "node",
                    str(ROOT / "apps/video-renderer/render.mjs"),
                    str(directory / "composition.json"),
                    str(directory / "visual-tmp.mp4"),
                ],
                timeout=3600,
            )
        else:
            raise ValueError("Unknown video renderer")
        put_json(directory / "renderer.json", {"renderer": backend})
        (directory / "visual-tmp.mp4").replace(visual)
    # A quiet original two-note bed moves with the spoken envelope.
    graph = (
        "[1:a]asplit[n][key];[2:a][key]sidechaincompress=threshold=0.012:ratio=6:attack=12:release=350[bed];"
        f"[n][bed]amix=inputs=2:normalize=0,afade=t=out:st={duration - 0.45}:d=0.45,"
    )
    bed = f"aevalsrc=0.018*sin(2*PI*110*t)+0.009*sin(2*PI*164.81*t):s=48000:d={duration:.4f}"
    base = ["-i", visual, "-i", directory / "narration.wav", "-f", "lavfi", "-i", bed]
    measured = ff(
        *base,
        "-filter_complex",
        graph + "loudnorm=I=-14:TP=-1.5:LRA=9:print_format=json[a]",
        "-map",
        "[a]",
        "-f",
        "null",
        "-",
    )
    measured = json.loads(measured.stderr[measured.stderr.rfind("{") :])
    norm = "loudnorm=I=-14:TP=-1.5:LRA=9:linear=true:" + ":".join(
        f"{key}={measured[field]}"
        for key, field in [
            ("measured_I", "input_i"),
            ("measured_TP", "input_tp"),
            ("measured_LRA", "input_lra"),
            ("measured_thresh", "input_thresh"),
            ("offset", "target_offset"),
        ]
    )
    stream = next(s for s in probe(visual)["streams"] if s["codec_type"] == "video")
    encoding = (
        ["-c:v", "copy"]
        if stream["pix_fmt"] == "yuv420p" and stream["codec_name"] == "h264"
        else [
            "-vf",
            "scale=out_range=tv:out_color_matrix=bt709,format=yuv420p",
            "-color_range",
            "tv",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-c:v",
            "libx264",
            "-crf",
            "18",
            "-preset",
            "fast",
            "-threads",
            "4",
        ]
    )
    ff(
        "-loglevel",
        "error",
        *base,
        "-filter_complex",
        graph + norm + "[a]",
        "-map",
        "0:v",
        "-map",
        "[a]",
        *encoding,
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-ar",
        "48000",
        "-ac",
        "2",
        "-movflags",
        "+faststart",
        directory / "final-tmp.mp4",
    )
    (directory / "final-tmp.mp4").replace(directory / "final.mp4")
    ff(
        "-loglevel",
        "error",
        "-i",
        directory / "final.mp4",
        "-vf",
        "scale=360:-2",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "26",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        directory / "preview.mp4",
    )
    ff(
        "-loglevel",
        "error",
        "-ss",
        "1",
        "-i",
        directory / "final.mp4",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        directory / "thumbnail.jpg",
    )


def quality(directory, project):
    spec = json.loads((directory / "composition.json").read_text())
    media = probe(directory / "final.mp4")
    video = next(s for s in media["streams"] if s["codec_type"] == "video")
    audio_stream = next(s for s in media["streams"] if s["codec_type"] == "audio")
    duration = float(media["format"]["duration"])
    expected = sum(s["durationFrames"] for s in spec["scenes"]) / spec["fps"]
    analysis = ff(
        "-nostats",
        "-i",
        directory / "final.mp4",
        "-vf",
        "scale=160:-2,blackdetect=d=1:pix_th=0.025,freezedetect=n=-55dB:d=4",
        "-af",
        "silencedetect=n=-55dB:d=3,loudnorm=I=-14:TP=-1:LRA=9:print_format=json",
        "-f",
        "null",
        "-",
    ).stderr
    loud = json.loads(analysis[analysis.rfind("{") :])
    cues = spec["captions"]
    checks = {
        "geometry": (video["width"], video["height"]) == (spec["width"], spec["height"]),
        "format": video["codec_name"] == "h264"
        and video["pix_fmt"] == "yuv420p"
        and audio_stream["codec_name"] == "aac",
        "frame_rate": video["avg_frame_rate"] == "30/1",
        "av_sync": abs(expected - duration) < 0.15,
        "duration": 65 - 0.1 <= duration <= 90 + 0.1,
        "loudness": abs(float(loud["input_i"]) + 14) <= 2,
        "peak": float(loud["input_tp"]) <= -0.8,
        "black_frames": "black_start:" not in analysis,
        "motion": "freeze_start:" not in analysis,
        "silence": "silence_start:" not in analysis,
        "captions": bool(cues)
        and all(0 <= q["startFrame"] < q["endFrame"] <= round(expected * 30) for q in cues),
    }
    issues = [
        {
            "code": k,
            "severity": "critical",
            "message": f"Technical check failed: {k}",
            "action": "Inspect the preview and revise affected scenes.",
        }
        for k, v in checks.items()
        if not v
    ]
    for issue in issues:
        marker = {"black_frames": "black_start", "motion": "freeze_start"}.get(issue["code"])
        if marker:
            frames = [int(float(v) * spec["fps"]) for v in re.findall(marker + r":\s*([0-9.]+)", analysis)]
            issue["scene_ids"] = [
                s["id"]
                for s in spec["scenes"]
                if any(s["startFrame"] <= f < s["startFrame"] + s["durationFrames"] for f in frames)
            ]
    return {
        "passed": all(checks.values()),
        "checks": checks,
        "issues": issues,
        "duration_seconds": duration,
        "width": video["width"],
        "height": video["height"],
        "integrated_lufs": float(loud["input_i"]),
        "true_peak_dbtp": float(loud["input_tp"]),
        "editorial_review": "required",
        "visual_evaluation": "operator review",
        "sha256": sha(directory / "final.mp4"),
    }
