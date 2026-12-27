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

TRAGIC_WORDS = {"million", "died", "dead", "killed", "casualties", "destroyed", "tragedy", "blood", "ruins", "fall", "massacre", "maut", "tabah", "shaheed"}
GUNSHOT_WORDS = {"shot", "gun", "assassination", "assassinated", "bullet", "fired", "sniper", "goli"}
FIRE_WORDS = {"fire", "burning", "flames", "smoke", "burned", "ash", "aag", "jal"}
WAR_WORDS = {"war", "tank", "tanks", "battle", "artillery", "army", "soldiers", "troops", "invasion", "jung", "fauj"}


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
    for c in [
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Bold.otf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond-Bold.ttf",
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    ]:
        if os.path.exists(c):
            return c
    matches = glob.glob("/usr/share/fonts/**/*Garamond*", recursive=True)
    return matches[0] if matches else "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"


def find_sans_font():
    for c in ["fonts/Montserrat-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]:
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


def generate_dark_orchestral_bgm(work_dir, total_dur):
    """Royalty-free dark documentary suspense strings + subtle war-drum pulse."""
    sr = 48000
    dur = max(10.0, total_dur + 2.0)
    n = int(sr * dur)
    rng = random.Random(99)
    raw_bgm = work_dir / "raw_auto_bgm.wav"
    bgm_wav = work_dir / "auto_bgm_orchestral.wav"

    # Dark D-minor orchestral drone (D2=73.42, A2=110.0, F3=174.61, D3=146.83)
    out = []
    lp = 0.0
    for i in range(n):
        t = i / sr
        u = t / dur
        swell = 0.72 + 0.28 * math.sin(2.0 * math.pi * 0.09 * t)
        # Slow ominous cello/string chord
        s1 = math.sin(2.0 * math.pi * 73.42 * t) * 0.40
        s2 = math.sin(2.0 * math.pi * 110.0 * t + 0.4) * 0.26
        s3 = math.sin(2.0 * math.pi * 146.83 * t + 1.1) * 0.16 * (0.6 + 0.4 * math.sin(0.25 * t))
        # Minor third tension enters mid-track
        s4 = math.sin(2.0 * math.pi * 174.61 * t) * (0.14 if 0.25 < u < 0.85 else 0.04)

        # Subtle war drum pulse during middle escalation (35% -> 80%)
        drum = 0.0
        if 0.35 <= u <= 0.82:
            bt = t % 1.25
            if bt < 0.35:
                d_env = math.exp(-9.5 * bt)
                d_phase = 2.0 * math.pi * (48.0 * bt + (45.0 / 12.0) * (1.0 - math.exp(-12.0 * bt)))
                drum = math.sin(d_phase) * d_env * 0.32

        lp = lp * 0.985 + rng.uniform(-1.0, 1.0) * 0.015
        val_l = (s1 + s2 + s3 + s4 + drum + lp * 0.35) * swell * 0.68
        val_r = (s1 + s2 * 0.96 + s3 * 1.04 + s4 + drum + lp * 0.35) * swell * 0.68
        out.append((val_l, val_r))

    write_stereo_wav(raw_bgm, out, sr)
    run([
        "ffmpeg", "-y", "-i", str(raw_bgm),
        "-af", "lowpass=f=1800,aecho=0.8:0.88:60|120:0.4|0.25,loudnorm=I=-16:TP=-1.5",
        "-ar", "48000", "-ac", "2", str(bgm_wav)
    ])
    return bgm_wav


def generate_cinematic_sfx(work_dir):
    """Synthesize documentary SFX: boom, 2 stereo whooshes, riser, gunshot echo, fire crackle, war rumble."""
    sr = 48000
    rng = random.Random(42)
    res = {}

    # 1. Deep Sub-Bass Boom (2.6s)
    raw_boom, boom_wav = work_dir / "raw_boom.wav", work_dir / "auto_sfx_boom.wav"
    out, lp = [], 0.0
    for i in range(int(sr * 2.6)):
        t = i / sr
        env = min(1.0, t / 0.008) * math.exp(-2.0 * t)
        phase = 2.0 * math.pi * (34.0 * t + (64.0 / 8.5) * (1.0 - math.exp(-8.5 * t)))
        sub = math.sin(phase) * 0.78 + math.sin(phase * 2.0) * 0.22 * math.exp(-4.5 * t)
        lp = lp * 0.92 + rng.uniform(-1.0, 1.0) * 0.08
        val = (sub + lp * 1.4 * math.exp(-13.0 * t)) * env * 0.92
        out.append((val, val))
    write_stereo_wav(raw_boom, out, sr)
    run(["ffmpeg", "-y", "-i", str(raw_boom), "-af", "lowpass=f=260,aecho=0.8:0.85:45|95:0.45|0.25,loudnorm=I=-13:TP=-1.0", "-ar", "48000", "-ac", "2", str(boom_wav)])
    res["boom"] = boom_wav

    # 2. Two Rotating Stereo Whooshes
    res["whoosh"] = []
    for wi, (wdur, pan_dir, f_peak) in enumerate([(0.85, 1, 0.24), (0.95, -1, 0.16)], 1):
        raw_w, w_wav = work_dir / f"raw_w{wi}.wav", work_dir / f"auto_sfx_whoosh{wi}.wav"
        wout, lp1, lp2 = [], 0.0, 0.0
        for i in range(int(sr * wdur)):
            t = i / sr
            u = t / wdur
            env = math.sin(math.pi * u) ** 1.7
            alpha = 0.02 + f_peak * (math.sin(math.pi * min(1.0, u * 1.05)) ** 2.2)
            lp1 += alpha * (rng.uniform(-1.0, 1.0) - lp1)
            lp2 += (alpha * 0.6) * (lp1 - lp2)
            sig = ((lp1 - lp2 * 0.45) * 1.9 + math.sin(2.0 * math.pi * (55.0 + 70.0 * env) * t) * 0.18) * env
            pan = 0.5 + 0.38 * pan_dir * (2.0 * u - 1.0)
            wout.append((sig * (1.0 - pan) * 1.4, sig * pan * 1.4))
        write_stereo_wav(raw_w, wout, sr)
        run(["ffmpeg", "-y", "-i", str(raw_w), "-af", "highpass=f=75,lowpass=f=3200,aecho=0.8:0.8:25:0.25,loudnorm=I=-15:TP=-1.0", "-ar", "48000", "-ac", "2", str(w_wav)])
        res["whoosh"].append(w_wav)

    # 3. Tension Riser (3.2s)
    raw_r, r_wav = work_dir / "raw_riser.wav", work_dir / "auto_sfx_riser.wav"
    rout, lp, p1, p2 = [], 0.0, 0.0, 0.0
    rdur = 3.2
    for i in range(int(sr * rdur)):
        t = i / sr
        u = t / rdur
        env = (u ** 2.1) * (1.0 if t < rdur - 0.03 else max(0.0, (rdur - t) / 0.03))
        freq = 44.0 + 130.0 * (u ** 2.0)
        p1 += 2.0 * math.pi * freq / sr
        p2 += 2.0 * math.pi * (freq * 1.5) / sr
        lp += (0.015 + 0.25 * (u ** 2.0)) * (rng.uniform(-1.0, 1.0) - lp)
        sig = (math.sin(p1) * 0.45 + math.sin(p2) * 0.25 + lp * 1.1) * env
        rout.append((sig, sig))
    write_stereo_wav(raw_r, rout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_r), "-af", "highpass=f=50,lowpass=f=3800,aecho=0.8:0.88:50|110:0.4|0.25,loudnorm=I=-14:TP=-1.0", "-ar", "48000", "-ac", "2", str(r_wav)])
    res["riser"] = r_wav

    # 4. Distant Gunshot Echo (1.8s)
    raw_g, g_wav = work_dir / "raw_gun.wav", work_dir / "auto_sfx_gunshot.wav"
    gout, lp = [], 0.0
    for i in range(int(sr * 1.8)):
        t = i / sr
        crack = rng.uniform(-1.0, 1.0) * math.exp(-38.0 * t)
        lp = lp * 0.88 + rng.uniform(-1.0, 1.0) * 0.12
        tail = lp * math.exp(-3.2 * t) * 0.65
        val = (crack * 0.9 + tail) * 0.85
        gout.append((val, val * 0.95))
    write_stereo_wav(raw_g, gout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_g), "-af", "highpass=f=110,lowpass=f=2400,aecho=0.8:0.75:90|210|380:0.45|0.28|0.15,loudnorm=I=-15:TP=-1.0", "-ar", "48000", "-ac", "2", str(g_wav)])
    res["gunshot"] = g_wav

    # 5. Fire Crackle (4.0s)
    raw_f, f_wav = work_dir / "raw_fire.wav", work_dir / "auto_sfx_fire.wav"
    fout, lp = [], 0.0
    for i in range(int(sr * 4.0)):
        t = i / sr
        env = min(1.0, t / 0.4) * min(1.0, (4.0 - t) / 0.5)
        lp = lp * 0.95 + rng.uniform(-1.0, 1.0) * 0.05
        pop = rng.uniform(-0.9, 0.9) if rng.random() < 0.0025 else 0.0
        val = (lp * 0.7 + pop) * env * 0.7
        fout.append((val, val))
    write_stereo_wav(raw_f, fout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_f), "-af", "highpass=f=180,lowpass=f=4500,loudnorm=I=-19:TP=-1.5", "-ar", "48000", "-ac", "2", str(f_wav)])
    res["fire"] = f_wav

    # 6. Distant Tank / Artillery Rumble (4.0s)
    raw_t, t_wav = work_dir / "raw_rumble.wav", work_dir / "auto_sfx_rumble.wav"
    tout, lp = [], 0.0
    for i in range(int(sr * 4.0)):
        t = i / sr
        env = min(1.0, t / 0.5) * min(1.0, (4.0 - t) / 0.6)
        lp = lp * 0.985 + rng.uniform(-1.0, 1.0) * 0.015
        sub = math.sin(2.0 * math.pi * 42.0 * t) * 0.35 + math.sin(2.0 * math.pi * 58.0 * t) * 0.2
        val = (lp * 2.5 + sub) * env * 0.7
        tout.append((val, val))
    write_stereo_wav(raw_t, tout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_t), "-af", "lowpass=f=220,loudnorm=I=-17:TP=-1.5", "-ar", "48000", "-ac", "2", str(t_wav)])
    res["rumble"] = t_wav

    return res


def find_inputs(input_dir):
    files = sorted(Path(input_dir).rglob("*"))
    videos = [f for f in files if f.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}]
    audios = [f for f in files if f.suffix.lower() in {".mp3", ".wav", ".m4a", ".aac", ".ogg"}]
    txts = [f for f in files if f.suffix.lower() in {".txt", ".md"} and "script" in f.stem.lower()]
    if not txts:
        txts = [f for f in files if f.suffix.lower() == ".txt"]
    script_file = txts[0] if txts else None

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
    return videos, voice, bgm, sfx, script_file


def analyze_script_cues(script_file, total_dur):
    """Map script keywords proportionally to timeline timestamps for tragic dips & topic SFX."""
    cues = {"tragic": [], "gunshot": [], "fire": [], "rumble": []}
    if not script_file or not script_file.exists():
        # Default dramatic/tragic turning point around 62% of timeline
        cues["tragic"].append((total_dur * 0.62, min(total_dur - 1.0, total_dur * 0.62 + 4.5)))
        return cues

    text = script_file.read_text(encoding="utf-8", errors="ignore")
    sentences = [s.strip() for s in re.split(r"[.!?\n]+", text) if s.strip()]
    if not sentences:
        cues["tragic"].append((total_dur * 0.62, min(total_dur - 1.0, total_dur * 0.62 + 4.5)))
        return cues

    total_chars = sum(len(s) for s in sentences)
    acc = 0
    for s in sentences:
        t_start = (acc / max(1, total_chars)) * (total_dur - 1.0)
        t_end = min(total_dur - 0.8, t_start + max(2.5, (len(s) / max(1, total_chars)) * total_dur))
        words = set(re.findall(r"[a-z]+", s.lower()))
        if words & TRAGIC_WORDS:
            cues["tragic"].append((t_start, t_end))
        if words & GUNSHOT_WORDS and len(cues["gunshot"]) < 2:
            cues["gunshot"].append(t_start + 0.3)
        if words & FIRE_WORDS and len(cues["fire"]) < 2:
            cues["fire"].append(t_start)
        if words & WAR_WORDS and len(cues["rumble"]) < 2:
            cues["rumble"].append(t_start)
        acc += len(s)

    if not cues["tragic"]:
        cues["tragic"].append((total_dur * 0.62, min(total_dur - 1.0, total_dur * 0.62 + 4.5)))
    return cues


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
    pause_len = min(1.75, max(1.15, spare / len(cut_points)))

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
        run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{pause_len:.3f}", "-c:a", "pcm_s16le", str(s_wav)])
        parts.extend([p_wav, s_wav])
        pauses.append((ct + offset, ct + offset + pause_len))
        offset += pause_len
        prev = ct

    last_wav = work_dir / "vo_seg_last.wav"
    run(["ffmpeg", "-y", "-i", str(vo_studio), "-ss", f"{prev:.3f}", "-af", "afade=t=in:st=0:d=0.05", "-c:a", "pcm_s16le", str(last_wav)])
    parts.append(last_wav)

    concat_txt = work_dir / "vo_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in parts))
    vo_paced = work_dir / "vo_paced.wav"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(vo_paced)])
    return vo_paced, pauses


def draw_parchment_scroll(out_png, date_text, serif_path, w, h):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if h > w:
        sx, sy, sw, sh, chain_top = 120, 292, 290, 82, 210
    else:
        sx, sy, sw, sh, chain_top = 84, 72, 300, 82, 0

    for cx in (sx + 38, sx + sw - 38):
        for cy in range(chain_top, sy, 14):
            draw.ellipse([cx - 5, cy, cx + 5, cy + 12], outline=(35, 30, 26,
