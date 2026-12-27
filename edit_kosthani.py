import argparse
import glob
import math
import os
import random
import re
import struct
import subprocess
import sys
import wave
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

VOICE_FILTER = (
    "highpass=f=75,"
    "equalizer=f=125:t=q:w=1.2:g=2.8,"
    "equalizer=f=280:t=q:w=1.5:g=-2.5,"
    "equalizer=f=2800:t=q:w=1.1:g=2.2,"
    "equalizer=f=5800:t=q:w=2.0:g=-2.2,"
    "treble=g=1.8:f=10500,"
    "acompressor=threshold=-20dB:ratio=2.2:attack=15:release=140:makeup=2,"
    "aecho=0.8:0.88:18:0.06,"
    "loudnorm=I=-15:TP=-1.2:LRA=8"
)

KOHISTANI_GRADE = (
    "eq=brightness=-0.06:contrast=1.18:saturation=0.82:gamma=0.92,"
    "colorbalance=rs=0.05:gs=0.01:bs=-0.05:rm=0.04:bm=-0.04,"
    "noise=alls=7:allf=t+u,"
    "vignette=PI/4.2"
)


def run(cmd):
    print("RUN:", " ".join(cmd))
    subprocess.run(cmd, check=True)


def get_duration(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path)
    ]).decode().strip()
    return float(out)


def has_audio(path):
    out = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "a",
        "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(path)
    ]).decode().strip()
    return bool(out)


def find_serif_font():
    candidates = [
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Bold.otf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond-Bold.ttf",
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    matches = glob.glob("/usr/share/fonts/**/*Garamond*", recursive=True)
    return matches[0] if matches else "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"


def find_sans_font():
    candidates = [
        "fonts/Montserrat-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    return "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


def write_stereo_wav(path, samples_lr, sr=48000):
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for l_val, r_val in samples_lr:
            li = max(-32767, min(32767, int(l_val * 32767)))
            ri = max(-32767, min(32767, int(r_val * 32767)))
            frames.extend(struct.pack("<hh", li, ri))
        wf.writeframes(frames)


def generate_cinematic_sfx(work_dir):
    """Synthesize broadcast-grade documentary SFX (boom, 2 whooshes, riser)."""
    sr = 48000
    rng = random.Random(42)

    # 1. Deep Sub-Bass Documentary Boom (2.6s)
    raw_boom = work_dir / "raw_boom.wav"
    boom_wav = work_dir / "auto_sfx_boom.wav"
    dur = 2.6
    n = int(sr * dur)
    out = []
    lp = 0.0
    for i in range(n):
        t = i / sr
        env = min(1.0, t / 0.008) * math.exp(-2.0 * t)
        phase = 2.0 * math.pi * (34.0 * t + (64.0 / 8.5) * (1.0 - math.exp(-8.5 * t)))
        sub = math.sin(phase) * 0.78 + math.sin(phase * 2.0) * 0.22 * math.exp(-4.5 * t)
        lp = lp * 0.92 + (rng.uniform(-1.0, 1.0)) * 0.08
        hit = lp * 1.4 * math.exp(-13.0 * t)
        val = (sub + hit) * env * 0.92
        out.append((val, val))
    write_stereo_wav(raw_boom, out, sr)
    run([
        "ffmpeg", "-y", "-i", str(raw_boom),
        "-af", "lowpass=f=260,aecho=0.8:0.85:45|95:0.45|0.25,loudnorm=I=-13:TP=-1.0",
        "-ar", "48000", "-ac", "2", str(boom_wav)
    ])

    # 2. Two Distinct Stereo Transition Whooshes
    whoosh_files = []
    for wi, (wdur, pan_dir, f_peak) in enumerate([(0.85, 1, 0.24), (0.95, -1, 0.16)], 1):
        raw_w = work_dir / f"raw_whoosh{wi}.wav"
        w_wav = work_dir / f"auto_sfx_whoosh{wi}.wav"
        wn = int(sr * wdur)
        wout = []
        lp1 = 0.0
        lp2 = 0.0
        for i in range(wn):
            t = i / sr
            u = t / wdur
            env = (math.sin(math.pi * u) ** 1.7)
            alpha = 0.02 + f_peak * (math.sin(math.pi * min(1.0, u * 1.05)) ** 2.2)
            noise = rng.uniform(-1.0, 1.0)
            lp1 = lp1 + alpha * (noise - lp1)
            lp2 = lp2 + (alpha * 0.6) * (lp1 - lp2)
            air = (lp1 - lp2 * 0.45) * 1.9 + math.sin(2.0 * math.pi * (55.0 + 70.0 * env) * t) * 0.18
            sig = air * env
            pan = 0.5 + 0.38 * pan_dir * (2.0 * u - 1.0)
            wout.append((sig * (1.0 - pan) * 1.4, sig * pan * 1.4))
        write_stereo_wav(raw_w, wout, sr)
        run([
            "ffmpeg", "-y", "-i", str(raw_w),
            "-af", "highpass=f=75,lowpass=f=3200,aecho=0.8:0.8:25:0.25,loudnorm=I=-15:TP=-1.0",
            "-ar", "48000", "-ac", "2", str(w_wav)
        ])
        whoosh_files.append(w_wav)

    # 3. Cinematic Suspense Riser (3.2s)
    raw_riser = work_dir / "raw_riser.wav"
    riser_wav = work_dir / "auto_sfx_riser.wav"
    rdur = 3.2
    rn = int(sr * rdur)
    rout = []
    lp = 0.0
    phase1 = 0.0
    phase2 = 0.0
    for i in range(rn):
        t = i / sr
        u = t / rdur
        env = (u ** 2.1) * (1.0 if t < rdur - 0.03 else max(0.0, (rdur - t) / 0.03))
        freq = 44.0 + 130.0 * (u ** 2.0)
        phase1 += 2.0 * math.pi * freq / sr
        phase2 += 2.0 * math.pi * (freq * 1.5) / sr
        alpha = 0.015 + 0.25 * (u ** 2.0)
        lp = lp + alpha * (rng.uniform(-1.0, 1.0) - lp)
        sig = (math.sin(phase1) * 0.45 + math.sin(phase2) * 0.25 + lp * 1.1) * env
        rout.append((sig, sig))
    write_stereo_wav(raw_riser, rout, sr)
    run([
        "ffmpeg", "-y", "-i", str(raw_riser),
        "-af", "highpass=f=50,lowpass=f=3800,aecho=0.8:0.88:50|110:0.4|0.25,loudnorm=I=-14:TP=-1.0",
        "-ar", "48000", "-ac", "2", str(riser_wav)
    ])

    return {"boom": boom_wav, "whoosh": whoosh_files, "riser": riser_wav}


def find_inputs(input_dir):
    files = sorted(Path(input_dir).rglob("*"))
    videos = [f for f in files if f.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}]
    audios = [f for f in files if f.suffix.lower() in {".mp3", ".wav", ".m4a", ".aac", ".ogg"}]

    bgm, voice = None, None
    sfx = {"boom": None, "whoosh": [], "riser": None}

    for a in audios:
        name = a.stem.lower()
        if "boom" in name or "thud" in name or "hit" in name:
            sfx["boom"] = a
        elif "whoosh" in name or "swoosh" in name:
            sfx["whoosh"].append(a)
        elif "riser" in name or "swell" in name:
            sfx["riser"] = a
        elif any(k in name for k in ["bgm", "music", "track", "score", "bg_"]):
            bgm = a
        elif any(k in name for k in ["voice", "vo", "narrat", "audio", "speech"]):
            voice = a

    if voice is None:
        used = {bgm, sfx["boom"], sfx["riser"], *sfx["whoosh"]}
        rem = [a for a in audios if a not in used]
        if rem:
            voice = rem[0]

    if not videos:
        sys.exit("ERROR: Input folder mein koi video clip nahi mila.")
    if not voice:
        sys.exit("ERROR: Input folder mein koi voiceover audio nahi mila.")
    return videos, voice, bgm, sfx


def detect_silences(wav_path):
    proc = subprocess.run(
        ["ffmpeg", "-i", str(wav_path), "-af", "silencedetect=noise=-35dB:d=0.35", "-f", "null", "-"],
        stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True
    )
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", proc.stderr)]
    return [(s + e) / 2.0 for s, e in zip(starts, ends) if s > 2.5]


def build_paced_voiceover(vo_studio, work_dir, total_clips_dur):
    vo_dur = get_duration(vo_studio)
    spare = max(0.0, total_clips_dur - vo_dur - 0.8)
    silences = detect_silences(vo_studio)

    max_pauses = min(4, int(spare // 1.35))
    if max_pauses <= 0 or not silences:
        return vo_studio, []

    step = max(1, len(silences) // (max_pauses + 1))
    cut_points = [silences[i] for i in range(step, len(silences), step)][:max_pauses]
    pause_len = min(1.6, max(1.15, spare / len(cut_points)))

    parts, pauses = [], []
    prev, offset = 0.0, 0.0
    for idx, ct in enumerate(cut_points):
        if ct <= prev + 1.0:
            continue
        p_wav = work_dir / f"vo_seg_{idx}.wav"
        seg_dur = ct - prev
        fade_out = max(0.0, seg_dur - 0.05)
        run([
            "ffmpeg", "-y", "-i", str(vo_studio), "-ss", f"{prev:.3f}", "-to", f"{ct:.3f}",
            "-af", f"afade=t=in:st=0:d=0.05,afade=t=out:st={fade_out:.3f}:d=0.05",
            "-c:a", "pcm_s16le", str(p_wav)
        ])
        s_wav = work_dir / f"vo_pause_{idx}.wav"
        run([
            "ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", f"{pause_len:.3f}", "-c:a", "pcm_s16le", str(s_wav)
        ])
        parts.extend([p_wav, s_wav])
        pauses.append((ct + offset, ct + offset + pause_len))
        offset += pause_len
        prev = ct

    last_wav = work_dir / "vo_seg_last.wav"
    run([
        "ffmpeg", "-y", "-i", str(vo_studio), "-ss", f"{prev:.3f}",
        "-af", "afade=t=in:st=0:d=0.05", "-c:a", "pcm_s16le", str(last_wav)
    ])
    parts.append(last_wav)

    concat_txt = work_dir / "vo_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in parts))
    vo_paced = work_dir / "vo_paced.wav"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(vo_paced)])
    return vo_paced, pauses


def draw_parchment_scroll(out_png, date_text, serif_path):
    w, h = 1080, 1920
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    sx, sy, sw, sh = 120, 292, 290, 82
    for cx in (sx + 38, sx + sw - 38):
        for cy in range(210, sy, 14):
            draw.ellipse([cx - 5, cy, cx + 5, cy + 12], outline=(35, 30, 26, 230), width=3)

    draw.rounded_rectangle([sx + 6, sy + 8, sx + sw + 6, sy + sh + 8], radius=10, fill=(0, 0, 0, 140))

    stops = [(125, 84, 31), (150, 104, 43), (133, 90, 34), (94, 61, 19)]
    grad = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grad)
    for x in range(sw):
        t = x / max(1, sw - 1) * (len(stops) - 1)
        i = min(len(stops) - 2, int(t))
        f = t - i
        r = int(stops[i][0] * (1 - f) + stops[i + 1][0] * f)
        g = int(stops[i][1] * (1 - f) + stops[i + 1][1] * f)
        b = int(stops[i][2] * (1 - f) + stops[i + 1][2] * f)
        gdraw.line([(x, 0), (x, sh)], fill=(r, g, b, 245))

    mask = Image.new("L", (sw, sh), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, sw, sh], radius=10, fill=255)
    img.paste(grad, (sx, sy), mask)
    draw.rounded_rectangle([sx, sy, sx + sw, sy + sh], radius=10, outline=(212, 168, 96, 190), width=2)

    font = ImageFont.truetype(serif_path, 46)
    tb = draw.textbbox((0, 0), date_text, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    tx = sx + (sw - tw) // 2
    ty = sy + (sh - th) // 2 - 6
    draw.text((tx + 2, ty + 3), date_text, font=font, fill=(0, 0, 0, 220))
    draw.text((tx, ty), date_text, font=font, fill=(255, 255, 255, 255))
    img.save(out_png)


def draw_hook_heading(out_png, kicker, title, serif_path):
    w, h = 1080, 1920
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_k = ImageFont.truetype(serif_path, 40)
    font_t = ImageFont.truetype(serif_path, 72)

    y = 430
    k_txt = kicker.upper()
    kb = draw.textbbox((0, 0), k_txt, font=font_k)
    kw = kb[2] - kb[0]
    draw.text(((w - kw) // 2 + 2, y + 2), k_txt, font=font_k, fill=(0, 0, 0, 220))
    draw.text(((w - kw) // 2, y), k_txt, font=font_k, fill=(230, 46, 61, 255))

    y += 56
    draw.rectangle([(w - 240) // 2, y, (w + 240) // 2, y + 3], fill=(200, 30, 43, 255))
    y += 22

    words = title.upper().split()
    lines, cur = [], ""
    for word in words:
        test = (cur + " " + word).strip()
        if draw.textbbox((0, 0), test, font=font_t)[2] <= 750:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)

    for line in lines:
        lb = draw.textbbox((0, 0), line, font=font_t)
        lw = lb[2] - lb[0]
        draw.text(((w - lw) // 2 + 3, y + 4), line, font=font_t, fill=(0, 0, 0, 230))
        draw.text(((w - lw) // 2, y), line, font=font_t, fill=(255, 255, 255, 255))
        y += 84

    img.save(out_png)


def draw_chapter_heading(out_png, stat_text, label_text, serif_path, sans_path):
    w, h = 1080, 1920
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_s = ImageFont.truetype(serif_path, 78)
    font_l = ImageFont.truetype(sans_path, 32)

    y = 560
    sb = draw.textbbox((0, 0), stat_text.upper(), font=font_s)
    sw = sb[2] - sb[0]
    draw.text(((w - sw) // 2 + 3, y + 4), stat_text.upper(), font=font_s, fill=(0, 0, 0, 230))
    draw.text(((w - sw) // 2, y), stat_text.upper(), font=font_s, fill=(255, 255, 255, 255))

    y += 96
    draw.rectangle([(w - 220) // 2, y, (w + 220) // 2, y + 3], fill=(200, 30, 43, 255))
    y += 22

    spaced = " ".join(list(label_text.upper()))
    lb = draw.textbbox((0, 0), spaced, font=font_l)
    lw = lb[2] - lb[0]
    draw.text(((w - lw) // 2 + 2, y + 2), spaced, font=font_l, fill=(0, 0, 0, 220))
    draw.text(((w - lw) // 2, y), spaced, font=font_l, fill=(245, 245, 245, 255))
    img.save(out_png)


def draw_crimson_vignette(out_png):
    w, h = 1080, 1920
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = img.load()
    cx, cy = w / 2.0, h / 2.0
    max_d = math.hypot(cx, cy)
    for y in range(0, h, 4):
        for x in range(0, w, 4):
            d = math.hypot(x - cx, y - cy) / max_d
            a = int(max(0.0, (d - 0.35) / 0.65) ** 1.6 * 112)
            if a > 0:
                for dy in range(4):
                    for dx in range(4):
                        if x + dx < w and y + dy < h:
                            px[x + dx, y + dy] = (200, 30, 43, a)
    img.save(out_png)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-file", required=True)
    parser.add_argument("--date-scroll", default="1914 AD")
    parser.add_argument("--kicker", default="HISTORICAL ARCHIVE")
    parser.add_argument("--title", default="THE UNTOLD STORY")
    parser.add_argument("--chapter-stat", default="")
    parser.add_argument("--chapter-label", default="")
    args = parser.parse_args()

    w, h = 1080, 1920
    work = Path("work")
    work.mkdir(exist_ok=True)
    Path(args.output_file).parent.mkdir(parents=True, exist_ok=True)

    videos, voice_raw, bgm_raw, sfx = find_inputs(args.input_dir)
    serif_font = find_serif_font()
    sans_font = find_sans_font()

    # Auto-generate studio cinematic SFX for any missing boom / whoosh / riser
    auto_sfx = generate_cinematic_sfx(work)
    if not sfx["boom"]:
        sfx["boom"] = auto_sfx["boom"]
    if not sfx["whoosh"]:
        sfx["whoosh"] = auto_sfx["whoosh"]
    if not sfx["riser"]:
        sfx["riser"] = auto_sfx["riser"]

    # 1. Master voiceover with 7-stage broadcast booth chain
    vo_studio = work / "vo_studio.wav"
    run(["ffmpeg", "-y", "-i", str(voice_raw), "-af", VOICE_FILTER, "-ar", "48000", "-ac", "2", str(vo_studio)])

    # 2. Sequential NON-REPEATING clips
    clip_durs = [max(0.5, get_duration(v) - 0.05) for v in videos]
    total_clips_dur = sum(clip_durs)

    # 3. Pace voiceover with natural 1.1s-1.8s breathing pauses
    vo_final, pauses = build_paced_voiceover(vo_studio, work, total_clips_dur)
    vo_final_dur = get_duration(vo_final)
    total_dur = total_clips_dur

    clip_files = []
    cut_times = []
    t_acc = 0.0

    for i, (v, dur) in enumerate(zip(videos, clip_durs)):
        z0, z1 = (1.00, 1.12) if i % 2 == 0 else (1.03, 1.14)
        vf = (
            f"fps=30,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
            f"scale=w='trunc({w}*({z0}+{z1 - z0:.3f}*t/{dur:.3f})/2)*2':"
            f"h='trunc({h}*({z0}+{z1 - z0:.3f}*t/{dur:.3f})/2)*2':eval=frame,"
            f"crop={w}:{h}:'(iw-ow)/2':'(ih-oh)/2',"
            f"{KOHISTANI_GRADE}"
        )
        if i > 0:
            vf += ",fade=t=in:st=0:d=0.20:color=#050404"
        if i < len(videos) - 1:
            vf += f",fade=t=out:st={max(0, dur - 0.14):.3f}:d=0.14:color=#050404"
            cut_times.append(t_acc + dur)
        else:
            vf += f",fade=t=out:st={max(0, dur - 0.65):.3f}:d=0.65:color=#050404"

        out_clip = work / f"clip_{i:03d}.mp4"
        cmd = ["ffmpeg", "-y", "-i", str(v), "-t", f"{dur:.3f}", "-vf", vf]
        if has_audio(v):
            cmd += [
                "-af", f"aresample=48000,afade=t=in:st=0:d=0.14,afade=t=out:st={max(0, dur - 0.14):.3f}:d=0.14",
                "-c:a", "aac", "-ar", "48000", "-ac", "2"
            ]
        else:
            cmd += [
                "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
                "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-ar", "48000", "-ac", "2"
            ]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", str(out_clip)]
        run(cmd)
        clip_files.append(out_clip)
        t_acc += dur

    concat_v = work / "clips_concat.txt"
    concat_v.write_text("\n".join(f"file '{c.resolve()}'" for c in clip_files))
    video_track = work / "video_track.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_v), "-c", "copy", str(video_track)])

    # 4. Overlays (NO captions)
    scroll_png = work / "scroll.png"
    hook_png = work / "hook.png"
    crimson_png = work / "crimson.png"
    draw_parchment_scroll(scroll_png, args.date_scroll, serif_font)
    draw_hook_heading(hook_png, args.kicker, args.title, serif_font)
    draw_crimson_vignette(crimson_png)

    has_chapter = bool(args.chapter_stat.strip() and args.chapter_label.strip())
    chapter_png = work / "chapter.png"
    if has_chapter:
        draw_chapter_heading(chapter_png, args.chapter_stat, args.chapter_label, serif_font, sans_font)

    # 5. Composite overlays + cinematic audio mix
    inputs = [
        "-i", str(video_track),   # 0
        "-i", str(vo_final),      # 1
        "-loop", "1", "-t", f"{total_dur:.3f}", "-i", str(scroll_png),   # 2
        "-loop", "1", "-t", "4.0", "-i", str(hook_png),                  # 3
        "-loop", "1", "-t", f"{total_dur:.3f}", "-i", str(crimson_png),  # 4
    ]
    next_idx = 5

    climax_start = total_dur * 0.62
    climax_end = min(total_dur - 0.8, climax_start + 5.0)
    vf_chain = [
        "[3:v]fade=t=out:st=3.4:d=0.5:alpha=1[hook];",
        f"[2:v]fade=t=out:st={max(0, total_dur - 0.8):.2f}:d=0.5:alpha=1[scroll];",
        "[0:v][scroll]overlay=0:0[v1];",
        "[v1][hook]overlay=0:0:enable='between(t,0,4.0)'[v2];",
        f"[v2][4:v]overlay=0:0:enable='between(t,{climax_start:.2f},{climax_end:.2f})'[v3];",
    ]
    v_last = "[v3]"

    if has_chapter:
        ch_start = total_dur * 0.45
        ch_end = ch_start + 3.4
        inputs += ["-loop", "1", "-t", "3.4", "-i", str(chapter_png)]
        ch_in = next_idx
        next_idx += 1
        vf_chain.append(f"[{ch_in}:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=2.9:d=0.45:alpha=1,setpts=PTS+{ch_start:.2f}/TB[chap];")
        vf_chain.append(f"{v_last}[chap]overlay=0:0:enable='between(t,{ch_start:.2f},{ch_end:.2f})'[v4];")
        v_last = "[v4]"

    if pauses:
        cond = "+".join(f"between(t,{p[0]:.2f},{p[1]:.2f})" for p in pauses)
        foley_vol = f"if(gt({cond},0),0.65,0.22)"
        bgm_vol = f"if(gt({cond},0),0.33,0.14)"
    else:
        foley_vol = "0.22"
        bgm_vol = "0.14"

    af_chain = [f"[0:a]volume='{foley_vol}':eval=frame[foley];"]
    mix_labels = ["[1:a]", "[foley]"]

    bgm_cut = max(1.0, min(vo_final_dur - 0.25, total_dur - 0.9))
    if bgm_raw:
        inputs += ["-stream_loop", "-1", "-i", str(bgm_raw)]
        bi = next_idx
        next_idx += 1
        af_chain.append(
            f"[{bi}:a]atrim=0:{bgm_cut + 0.1:.3f},volume='{bgm_vol}':eval=frame,"
            f"afade=t=out:st={bgm_cut:.3f}:d=0.08[bgm];"
        )
        mix_labels.append("[bgm]")

    # SFX 1: Deep Cinematic Booms (Frame 0 hook, climax hit, breathing pauses, closing thud)
    boom_times = [0.03, climax_start, bgm_cut]
    for p_start, _ in pauses[:2]:
        if all(abs(p_start - bt) > 2.5 for bt in boom_times):
            boom_times.append(p_start)
    for bi_idx, bt in enumerate(boom_times):
        inputs += ["-i", str(sfx["boom"])]
        si = next_idx
        next_idx += 1
        dms = max(0, int(bt * 1000))
        af_chain.append(f"[{si}:a]adelay={dms}|{dms},volume=0.95[boom{bi_idx}];")
        mix_labels.append(f"[boom{bi_idx}]")

    # SFX 2: Rotating Stereo Whooshes across every clip cut
    for ci, ct in enumerate(cut_times[:12]):
        wf = sfx["whoosh"][ci % len(sfx["whoosh"])]
        inputs += ["-i", str(wf)]
        si = next_idx
        next_idx += 1
        dms = max(0, int((ct - 0.35) * 1000))
        af_chain.append(f"[{si}:a]adelay={dms}|{dms},volume=0.72[w{ci}];")
        mix_labels.append(f"[w{ci}]")

    # SFX 3: Cinematic Tension Riser building into climax hit
    riser_start = max(0.5, climax_start - 3.1)
    inputs += ["-i", str(sfx["riser"])]
    si = next_idx
    next_idx += 1
    dms = int(riser_start * 1000)
    af_chain.append(f"[{si}:a]adelay={dms}|{dms},volume=0.75[riser];")
    mix_labels.append("[riser]")

    af_chain.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:normalize=0[aout]")

    run([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", "".join(vf_chain) + "".join(af_chain),
        "-map", v_last, "-map", "[aout]",
        "-t", f"{total_dur:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(args.output_file),
    ])
    print("DONE! Kosthani Style video with cinematic SFX saved:", args.output_file)


if __name__ == "__main__":
    main()
