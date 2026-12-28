import argparse
import glob
import json
import math
import os
import random
import re
import struct
import subprocess
import sys
import urllib.parse
import urllib.request
import wave
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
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

# Fast Kohistani color grade (no heavy per-pixel vignette/temporal noise)
KOHISTANI_GRADE_FAST = (
    "eq=brightness=-0.06:contrast=1.18:saturation=0.82:gamma=0.92,"
    "colorbalance=rs=0.05:gs=0.01:bs=-0.05:rm=0.04:bm=-0.04"
)

TRAGIC_WORDS = {
    "million", "died", "dead", "killed", "casualties", "destroyed",
    "tragedy", "blood", "ruins", "fall", "massacre", "maut", "tabah", "shaheed"
}
GUNSHOT_WORDS = {"shot", "gun", "assassination", "assassinated", "bullet", "fired", "sniper", "goli"}
FIRE_WORDS = {"fire", "burning", "flames", "smoke", "burned", "ash", "aag", "jal"}
WAR_WORDS = {"war", "tank", "tanks", "battle", "artillery", "army", "soldiers", "troops", "invasion", "jung", "fauj"}
MYSTERY_WORDS = {"secret", "mystery", "hidden", "truth", "conspiracy", "spy", "unknown", "raaz", "sach"}
MONEY_WORDS = {"money", "bank", "billion", "dollar", "crash", "economy", "rich", "gold", "empire", "paisa", "karobar"}


def run(cmd):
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


def pick_jamendo_tags(mood, title, kicker, script_file):
    mood_map = {
        "War / Epic": "epic+cinematic+orchestral",
        "Dark Mystery": "dark+suspense+cinematic",
        "Tragic / Emotional": "sad+cinematic+strings",
        "Historical": "cinematic+orchestral+documentary",
        "Money / Thriller": "tension+cinematic+suspense",
    }
    if mood in mood_map:
        return mood_map[mood]

    corpus = f"{title} {kicker} "
    if script_file and script_file.exists():
        corpus += script_file.read_text(encoding="utf-8", errors="ignore")
    words = set(re.findall(r"[a-z]+", corpus.lower()))

    scores = {
        "epic+cinematic+orchestral": len(words & WAR_WORDS),
        "sad+cinematic+strings": len(words & TRAGIC_WORDS),
        "dark+suspense+cinematic": len(words & MYSTERY_WORDS),
        "tension+cinematic+suspense": len(words & MONEY_WORDS),
    }
    best_tags = max(scores, key=scores.get)
    return best_tags if scores[best_tags] > 0 else "cinematic+orchestral+dark"


def fetch_jamendo_bgm(work_dir, client_id, mood, title, kicker, script_file):
    if not client_id:
        return None
    tags = pick_jamendo_tags(mood, title, kicker, script_file)
    print(f"Searching Jamendo BGM | Mood: {mood} | Tags: {tags}", flush=True)

    for tag_query in [tags, "cinematic+orchestral", "cinematic"]:
        params = urllib.parse.urlencode({
            "client_id": client_id,
            "format": "json",
            "limit": 20,
            "vocalinstrumental": "instrumental",
            "fuzzytags": tag_query,
            "order": "popularity_total",
            "audioformat": "mp32",
        })
        url = f"https://api.jamendo.com/v3.0/tracks/?{params}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "KosthaniAutoEditor/1.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            results = data.get("results", [])
            usable = [
                r for r in results
                if (r.get("audiodownload") or r.get("audio")) and int(r.get("duration", 0)) >= 45
            ]
            if not usable:
                continue
            chosen = random.choice(usable[:10])
            dl_url = chosen.get("audiodownload") if chosen.get("audiodownload_allowed") else chosen.get("audio")
            if not dl_url:
                dl_url = chosen.get("audio")
            raw_mp3 = work_dir / "jamendo_bgm_raw.mp3"
            norm_wav = work_dir / "jamendo_bgm.wav"
            print(f"Selected Jamendo BGM: '{chosen.get('name')}' by {chosen.get('artist_name')} ({chosen.get('duration')}s)", flush=True)
            dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "KosthaniAutoEditor/1.0"})
            with urllib.request.urlopen(dl_req, timeout=60) as audio_resp:
                raw_mp3.write_bytes(audio_resp.read())
            run([
                "ffmpeg", "-y", "-i", str(raw_mp3),
                "-af", "loudnorm=I=-14:TP=-1.2",
                "-ar", "48000", "-ac", "2", str(norm_wav)
            ])
            raw_mp3.unlink(missing_ok=True)
            return norm_wav
        except Exception as e:
            print(f"Jamendo fetch warning ({tag_query}): {e}", flush=True)
    return None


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
    sr = 48000
    dur = max(16.0, min(48.0, total_dur + 2.0))
    n = int(sr * dur)
    raw_bgm = work_dir / "raw_auto_bgm.wav"
    bgm_wav = work_dir / "auto_bgm_orchestral.wav"

    chords = [
        (73.42, 146.83, 220.00, [293.66, 349.23, 440.00, 349.23]),
        (58.27, 116.54, 174.61, [233.08, 293.66, 349.23, 293.66]),
        (98.00, 146.83, 196.00, [293.66, 392.00, 466.16, 392.00]),
        (55.00, 110.00, 164.81, [220.00, 277.18, 329.63, 277.18]),
    ]
    out, two_pi = [], 2.0 * math.pi
    for i in range(n):
        t = i / sr
        u = t / dur
        bar_idx = int(t // 4.0) % 4
        bar_t = t % 4.0
        bass_f, low_f, mid_f, arp = chords[bar_idx]
        chord_env = min(1.0, bar_t / 0.35) * min(1.0, (4.0 - bar_t) / 0.25)
        swell = 0.78 + 0.22 * math.sin(two_pi * 0.12 * t)
        str_l = (math.sin(two_pi * bass_f * t) * 0.34 + math.sin(two_pi * low_f * t) * 0.22 + math.sin(two_pi * mid_f * 1.003 * t) * 0.18) * (0.45 + 0.55 * chord_env)
        str_r = (math.sin(two_pi * bass_f * t) * 0.34 + math.sin(two_pi * low_f * 0.997 * t) * 0.22 + math.sin(two_pi * mid_f * 0.997 * t) * 0.18) * (0.45 + 0.55 * chord_env)
        nt = bar_t % 0.5
        note_f = arp[int(bar_t // 0.5) % 4]
        p_env = min(1.0, nt / 0.012) * math.exp(-3.8 * nt)
        piano = (math.sin(two_pi * note_f * t) * 0.30 + math.sin(two_pi * note_f * 2.0 * t) * 0.14 * math.exp(-5.5 * nt)) * p_env
        drum = 0.0
        if 0.25 <= u <= 0.88 and (t % 1.0) < 0.32:
            bt = t % 1.0
            drum = math.sin(two_pi * (50.0 * bt + (45.0 / 12.0) * (1.0 - math.exp(-12.0 * bt)))) * math.exp(-10.0 * bt) * 0.26
        out.append(((str_l + piano * 0.92 + drum) * swell * 0.72, (str_r + piano * 1.08 + drum) * swell * 0.72))

    write_stereo_wav(raw_bgm, out, sr)
    run(["ffmpeg", "-y", "-i", str(raw_bgm), "-af", "highpass=f=45,lowpass=f=3600,aecho=0.8:0.86:70|150:0.38|0.22,loudnorm=I=-14:TP=-1.2", "-ar", "48000", "-ac", "2", str(bgm_wav)])
    raw_bgm.unlink(missing_ok=True)
    return bgm_wav


def generate_cinematic_sfx(work_dir):
    sr = 48000
    rng = random.Random(42)
    res = {}

    raw_boom, boom_wav = work_dir / "raw_boom.wav", work_dir / "auto_sfx_boom.wav"
    out, lp = [], 0.0
    for i in range(int(sr * 2.4)):
        t = i / sr
        env = min(1.0, t / 0.012) * math.exp(-2.2 * t)
        phase = 2.0 * math.pi * (36.0 * t + (58.0 / 8.5) * (1.0 - math.exp(-8.5 * t)))
        sub = math.sin(phase) * 0.78 + math.sin(phase * 2.0) * 0.20 * math.exp(-5.0 * t)
        lp = lp * 0.93 + rng.uniform(-1.0, 1.0) * 0.07
        val = (sub + lp * 1.1 * math.exp(-14.0 * t)) * env * 0.85
        out.append((val, val))
    write_stereo_wav(raw_boom, out, sr)
    run(["ffmpeg", "-y", "-i", str(raw_boom), "-af", "lowpass=f=220,aecho=0.8:0.84:45|95:0.40|0.20,loudnorm=I=-16:TP=-1.5", "-ar", "48000", "-ac", "2", str(boom_wav)])
    raw_boom.unlink(missing_ok=True)
    res["boom"] = boom_wav

    res["whoosh"] = []
    for wi, (wdur, pan_dir, f_peak) in enumerate([(0.75, 1, 0.18), (0.85, -1, 0.13)], 1):
        raw_w, w_wav = work_dir / f"raw_w{wi}.wav", work_dir / f"auto_sfx_whoosh{wi}.wav"
        wout, lp1, lp2 = [], 0.0, 0.0
        for i in range(int(sr * wdur)):
            t = i / sr
            u = t / wdur
            env = math.sin(math.pi * u) ** 2.0
            alpha = 0.015 + f_peak * (math.sin(math.pi * min(1.0, u * 1.05)) ** 2.2)
            lp1 += alpha * (rng.uniform(-1.0, 1.0) - lp1)
            lp2 += (alpha * 0.55) * (lp1 - lp2)
            sig = ((lp1 - lp2 * 0.45) * 1.6 + math.sin(2.0 * math.pi * (55.0 + 60.0 * env) * t) * 0.14) * env
            pan = 0.5 + 0.35 * pan_dir * (2.0 * u - 1.0)
            wout.append((sig * (1.0 - pan) * 1.3, sig * pan * 1.3))
        write_stereo_wav(raw_w, wout, sr)
        run(["ffmpeg", "-y", "-i", str(raw_w), "-af", "highpass=f=90,lowpass=f=2400,aecho=0.8:0.8:25:0.20,loudnorm=I=-18:TP=-1.5", "-ar", "48000", "-ac", "2", str(w_wav)])
        raw_w.unlink(missing_ok=True)
        res["whoosh"].append(w_wav)

    raw_r, r_wav = work_dir / "raw_riser.wav", work_dir / "auto_sfx_riser.wav"
    rout, lp, p1, p2 = [], 0.0, 0.0, 0.0
    rdur = 3.0
    for i in range(int(sr * rdur)):
        t = i / sr
        u = t / rdur
        env = (u ** 2.2) * (1.0 if t < rdur - 0.04 else max(0.0, (rdur - t) / 0.04))
        freq = 44.0 + 115.0 * (u ** 2.0)
        p1 += 2.0 * math.pi * freq / sr
        p2 += 2.0 * math.pi * (freq * 1.5) / sr
        lp += (0.012 + 0.20 * (u ** 2.0)) * (rng.uniform(-1.0, 1.0) - lp)
        sig = (math.sin(p1) * 0.40 + math.sin(p2) * 0.22 + lp * 0.85) * env
        rout.append((sig, sig))
    write_stereo_wav(raw_r, rout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_r), "-af", "highpass=f=60,lowpass=f=2800,aecho=0.8:0.86:50|110:0.35|0.20,loudnorm=I=-18:TP=-1.5", "-ar", "48000", "-ac", "2", str(r_wav)])
    raw_r.unlink(missing_ok=True)
    res["riser"] = r_wav

    raw_g, g_wav = work_dir / "raw_gun.wav", work_dir / "auto_sfx_gunshot.wav"
    gout, lp = [], 0.0
    for i in range(int(sr * 1.8)):
        t = i / sr
        crack = rng.uniform(-1.0, 1.0) * math.exp(-38.0 * t)
        lp = lp * 0.88 + rng.uniform(-1.0, 1.0) * 0.12
        val = (crack * 0.8 + lp * math.exp(-3.2 * t) * 0.60) * 0.80
        gout.append((val, val * 0.95))
    write_stereo_wav(raw_g, gout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_g), "-af", "highpass=f=120,lowpass=f=2000,aecho=0.8:0.75:90|210|380:0.42|0.25|0.12,loudnorm=I=-18:TP=-1.5", "-ar", "48000", "-ac", "2", str(g_wav)])
    raw_g.unlink(missing_ok=True)
    res["gunshot"] = g_wav

    raw_f, f_wav = work_dir / "raw_fire.wav", work_dir / "auto_sfx_fire.wav"
    fout, lp = [], 0.0
    for i in range(int(sr * 4.0)):
        t = i / sr
        env = min(1.0, t / 0.4) * min(1.0, (4.0 - t) / 0.5)
        lp = lp * 0.95 + rng.uniform(-1.0, 1.0) * 0.05
        pop = rng.uniform(-0.8, 0.8) if rng.random() < 0.002 else 0.0
        val = (lp * 0.65 + pop) * env * 0.65
        fout.append((val, val))
    write_stereo_wav(raw_f, fout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_f), "-af", "highpass=f=200,lowpass=f=4000,loudnorm=I=-22:TP=-1.5", "-ar", "48000", "-ac", "2", str(f_wav)])
    raw_f.unlink(missing_ok=True)
    res["fire"] = f_wav

    raw_t, t_wav = work_dir / "raw_rumble.wav", work_dir / "auto_sfx_rumble.wav"
    tout, lp = [], 0.0
    for i in range(int(sr * 4.0)):
        t = i / sr
        env = min(1.0, t / 0.5) * min(1.0, (4.0 - t) / 0.6)
        lp = lp * 0.985 + rng.uniform(-1.0, 1.0) * 0.015
        sub = math.sin(2.0 * math.pi * 42.0 * t) * 0.30 + math.sin(2.0 * math.pi * 58.0 * t) * 0.18
        val = (lp * 2.2 + sub) * env * 0.65
        tout.append((val, val))
    write_stereo_wav(raw_t, tout, sr)
    run(["ffmpeg", "-y", "-i", str(raw_t), "-af", "lowpass=f=200,loudnorm=I=-20:TP=-1.5", "-ar", "48000", "-ac", "2", str(t_wav)])
    raw_t.unlink(missing_ok=True)
    res["rumble"] = t_wav

    return res


def extract_zips(input_dir):
    for zp in list(Path(input_dir).rglob("*.zip")):
        print("Extracting ZIP:", zp, flush=True)
        with zipfile.ZipFile(zp, "r") as zf:
            zf.extractall(zp.parent)
        zp.unlink(missing_ok=True)


def find_inputs(input_dir):
    extract_zips(input_dir)
    files = sorted(Path(input_dir).rglob("*"), key=lambda p: p.name.lower())
    videos = [f for f in files if f.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"} and not f.name.startswith("._")]
    audios = [f for f in files if f.suffix.lower() in {".mp3", ".wav", ".m4a", ".aac", ".ogg"} and not f.name.startswith("._")]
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
    print(f"Found {len(videos)} video clips, voiceover: {voice.name}", flush=True)
    return videos, voice, bgm, sfx, script_file


def analyze_script_cues(script_file, total_dur):
    cues = {"tragic": [], "gunshot": [], "fire": [], "rumble": []}
    if not script_file or not script_file.exists():
        cues["tragic"].append((total_dur * 0.62, min(total_dur - 1.0, total_dur * 0.62 + 5.0)))
        return cues

    text = script_file.read_text(encoding="utf-8", errors="ignore")
    sentences = [s.strip() for s in re.split(r"[.!?\n]+", text) if s.strip()]
    if not sentences:
        cues["tragic"].append((total_dur * 0.62, min(total_dur - 1.0, total_dur * 0.62 + 5.0)))
        return cues

    total_chars = sum(len(s) for s in sentences)
    acc = 0
    for s in sentences:
        t_start = (acc / max(1, total_chars)) * (total_dur - 1.0)
        t_end = min(total_dur - 0.8, t_start + max(3.0, (len(s) / max(1, total_chars)) * total_dur))
        words = set(re.findall(r"[a-z]+", s.lower()))
        if words & TRAGIC_WORDS:
            cues["tragic"].append((t_start, t_end))
        if words & GUNSHOT_WORDS and len(cues["gunshot"]) < 4:
            cues["gunshot"].append(t_start + 0.3)
        if words & FIRE_WORDS and len(cues["fire"]) < 4:
            cues["fire"].append(t_start)
        if words & WAR_WORDS and len(cues["rumble"]) < 4:
            cues["rumble"].append(t_start)
        acc += len(s)

    if not cues["tragic"]:
        cues["tragic"].append((total_dur * 0.62, min(total_dur - 1.0, total_dur * 0.62 + 5.0)))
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

    max_pauses = min(14, int(spare // 1.35))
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
    for p in parts:
        p.unlink(missing_ok=True)
    return vo_paced, pauses


def draw_dark_vignette(out_png, w, h):
    """Pre-rendered static vignette overlay (100x faster than FFmpeg vignette filter)."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = img.load()
    cx, cy = w / 2.0, h / 2.0
    max_d = math.hypot(cx, cy)
    for y in range(0, h, 8):
        for x in range(0, w, 8):
            d = math.hypot(x - cx, y - cy) / max_d
            a = int(max(0.0, (d - 0.42) / 0.58) ** 1.8 * 115)
            if a > 0:
                for dy in range(8):
                    for dx in range(8):
                        if x + dx < w and y + dy < h:
                            px[x + dx, y + dy] = (0, 0, 0, a)
    img.save(out_png)


def draw_parchment_scroll(out_png, date_text, serif_path, w, h):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    if h > w:
        sx, sy, sw, sh, chain_top = 120, 292, 290, 82, 210
    else:
        sx, sy, sw, sh, chain_top = 84, 72, 300, 82, 0

    for cx in (sx + 38, sx + sw - 38):
        for cy in range(chain_top, sy, 14):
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
    tx = sx + (sw - (tb[2] - tb[0])) // 2
    ty = sy + (sh - (tb[3] - tb[1])) // 2 - 6
    draw.text((tx + 2, ty + 3), date_text, font=font, fill=(0, 0, 0, 220))
    draw.text((tx, ty), date_text, font=font, fill=(255, 255, 255, 255))
    img.save(out_png)


def draw_hook_heading(out_png, kicker, title, serif_path, w, h):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    is_v = h > w
    font_k = ImageFont.truetype(serif_path, 40 if is_v else 42)
    font_t = ImageFont.truetype(serif_path, 72 if is_v else 84)
    rule_w, max_w, y = (240, 750, 430) if is_v else (300, 1400, 340)

    k_txt = kicker.upper()
    kb = draw.textbbox((0, 0), k_txt, font=font_k)
    kw = kb[2] - kb[0]
    draw.text(((w - kw) // 2 + 2, y + 2), k_txt, font=font_k, fill=(0, 0, 0, 220))
    draw.text(((w - kw) // 2, y), k_txt, font=font_k, fill=(230, 46, 61, 255))

    y += 58
    draw.rectangle([(w - rule_w) // 2, y, (w + rule_w) // 2, y + 3], fill=(200, 30, 43, 255))
    y += 22

    lines, cur = [], ""
    for word in title.upper().split():
        test = (cur + " " + word).strip()
        if draw.textbbox((0, 0), test, font=font_t)[2] <= max_w:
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
        y += 84 if is_v else 96
    img.save(out_png)


def draw_chapter_heading(out_png, stat_text, label_text, serif_path, sans_path, w, h):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    is_v = h > w
    font_s = ImageFont.truetype(serif_path, 78 if is_v else 86)
    font_l = ImageFont.truetype(sans_path, 32 if is_v else 34)
    rule_w, y = (220, 560) if is_v else (280, 380)

    sb = draw.textbbox((0, 0), stat_text.upper(), font=font_s)
    sw = sb[2] - sb[0]
    draw.text(((w - sw) // 2 + 3, y + 4), stat_text.upper(), font=font_s, fill=(0, 0, 0, 230))
    draw.text(((w - sw) // 2, y), stat_text.upper(), font=font_s, fill=(255, 255, 255, 255))

    y += 96 if is_v else 104
    draw.rectangle([(w - rule_w) // 2, y, (w + rule_w) // 2, y + 3], fill=(200, 30, 43, 255))
    y += 22

    spaced = " ".join(list(label_text.upper()))
    lb = draw.textbbox((0, 0), spaced, font=font_l)
    lw = lb[2] - lb[0]
    draw.text(((w - lw) // 2 + 2, y + 2), spaced, font=font_l, fill=(0, 0, 0, 220))
    draw.text(((w - lw) // 2, y), spaced, font=font_l, fill=(245, 245, 245, 255))
    img.save(out_png)


def draw_crimson_vignette(out_png, w, h):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = img.load()
    cx, cy = w / 2.0, h / 2.0
    max_d = math.hypot(cx, cy)
    for y in range(0, h, 8):
        for x in range(0, w, 8):
            d = math.hypot(x - cx, y - cy) / max_d
            a = int(max(0.0, (d - 0.35) / 0.65) ** 1.6 * 112)
            if a > 0:
                for dy in range(8):
                    for dx in range(8):
                        if x + dx < w and y + dy < h:
                            px[x + dx, y + dy] = (200, 30, 43, a)
    img.save(out_png)


def render_single_clip(idx, total, v, dur, w, h, is_dramatic, work, is_first, is_last):
    """Fast clip encoder: ultrafast preset + clean grade + dip-to-black + NO slow scale:eval=frame."""
    vf = f"fps=30,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},{KOHISTANI_GRADE_FAST}"
    if not is_first:
        vf += ",fade=t=in:st=0:d=0.18:color=#050404"
    if not is_last:
        vf += f",fade=t=out:st={max(0, dur - 0.14):.3f}:d=0.14:color=#050404"
    else:
        vf += f",fade=t=out:st={max(0, dur - 0.65):.3f}:d=0.65:color=#050404"

    # Fast alternating punch-in crop (subtle zoom without re-initializing swscale every frame)
    if is_dramatic:
        cw, ch = int(w * 0.90) // 2 * 2, int(h * 0.90) // 2 * 2
        vf = f"fps=30,scale={w}:{h}:force_original_aspect_ratio=increase,crop={cw}:{ch},scale={w}:{h},{KOHISTANI_GRADE_FAST}"
        if not is_first:
            vf += ",fade=t=in:st=0:d=0.18:color=#050404"
        if not is_last:
            vf += f",fade=t=out:st={max(0, dur - 0.14):.3f}:d=0.14:color=#050404"
        else:
            vf += f",fade=t=out:st={max(0, dur - 0.65):.3f}:d=0.65:color=#050404"

    out_clip = work / f"clip_{idx:04d}.mp4"
    if has_audio(v):
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(v),
            "-t", f"{dur:.3f}", "-vf", vf,
            "-af", f"aresample=48000,afade=t=in:st=0:d=0.14,afade=t=out:st={max(0, dur - 0.14):.3f}:d=0.14",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k", str(out_clip)
        ]
    else:
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(v),
            "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
            "-t", f"{dur:.3f}", "-vf", vf,
            "-map", "0:v:0", "-map", "1:a:0",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-ar", "48000", "-ac", "2", "-b:a", "160k", str(out_clip)
        ]
    subprocess.run(cmd, check=True)
    v.unlink(missing_ok=True)
    if (idx + 1) % 10 == 0 or idx == total - 1:
        print(f"Rendered {idx + 1}/{total} clips...", flush=True)
    return idx, out_clip


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-file", required=True)
    parser.add_argument("--aspect", default="9:16", choices=["9:16", "16:9"])
    parser.add_argument("--bgm-mood", default="Auto")
    parser.add_argument("--date-scroll", default="1914 AD")
    parser.add_argument("--kicker", default="HISTORICAL ARCHIVE")
    parser.add_argument("--title", default="THE UNTOLD STORY")
    parser.add_argument("--chapter-stat", default="")
    parser.add_argument("--chapter-label", default="")
    args = parser.parse_args()

    w, h = (1080, 1920) if args.aspect == "9:16" else (1920, 1080)
    work = Path("work")
    work.mkdir(exist_ok=True)
    Path(args.output_file).parent.mkdir(parents=True, exist_ok=True)

    videos, voice_raw, bgm_raw, sfx, script_file = find_inputs(args.input_dir)
    serif_font = find_serif_font()
    sans_font = find_sans_font()

    print("1/4 Mastering studio voiceover...", flush=True)
    vo_studio = work / "vo_studio.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice_raw), "-af", VOICE_FILTER, "-ar", "48000", "-ac", "2", str(vo_studio)])

    clip_durs = [min(8.0, max(0.5, get_duration(v) - 0.05)) for v in videos]
    total_dur = sum(clip_durs)

    vo_final, pauses = build_paced_voiceover(vo_studio, work, total_dur)
    if vo_final != vo_studio:
        vo_studio.unlink(missing_ok=True)
    vo_final_dur = get_duration(vo_final)
    cues = analyze_script_cues(script_file, total_dur)
    tragic_windows = cues["tragic"][:5]
    climax_start = tragic_windows[0][0]

    auto_sfx = generate_cinematic_sfx(work)
    if not sfx["boom"]:
        sfx["boom"] = auto_sfx["boom"]
    if not sfx["whoosh"]:
        sfx["whoosh"] = auto_sfx["whoosh"]
    if not sfx["riser"]:
        sfx["riser"] = auto_sfx["riser"]

    if not bgm_raw:
        jamendo_id = os.environ.get("JAMENDO_CLIENT_ID", "").strip()
        bgm_raw = fetch_jamendo_bgm(work, jamendo_id, args.bgm_mood, args.title, args.kicker, script_file)
    if not bgm_raw and Path("assets").exists():
        repo_bgms = [f for f in sorted(Path("assets").rglob("*")) if f.suffix.lower() in {".mp3", ".wav", ".m4a"}]
        if repo_bgms:
            bgm_raw = repo_bgms[0]
    if not bgm_raw:
        bgm_raw = generate_dark_orchestral_bgm(work, total_dur)
    print("USING BGM TRACK:", bgm_raw, flush=True)

    # 2/4 Render all clips in parallel using all available CPU cores
    cut_times, t_acc = [], 0.0
    jobs = []
    for i, (v, dur) in enumerate(zip(videos, clip_durs)):
        is_dramatic = any(not (t_acc + dur < ts or t_acc > te) for ts, te in tragic_windows)
        jobs.append((i, v, dur, is_dramatic, i == 0, i == len(videos) - 1))
        if i < len(videos) - 1:
            cut_times.append(t_acc + dur)
        t_acc += dur

    print(f"2/4 Rendering {len(jobs)} clips in parallel ({os.cpu_count() or 2} CPUs)...", flush=True)
    rendered_map = {}
    with ThreadPoolExecutor(max_workers=max(1, os.cpu_count() or 2)) as ex:
        futs = [
            ex.submit(render_single_clip, i, len(jobs), v, dur, w, h, dram, work, is_f, is_l)
            for (i, v, dur, dram, is_f, is_l) in jobs
        ]
        for fut in as_completed(futs):
            idx, path = fut.result()
            rendered_map[idx] = path

    clip_files = [rendered_map[i] for i in range(len(jobs))]
    concat_v = work / "clips_concat.txt"
    concat_v.write_text("\n".join(f"file '{c.resolve()}'" for c in clip_files))
    video_track = work / "video_track.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", str(concat_v), "-c", "copy", str(video_track)])
    for c in clip_files:
        c.unlink(missing_ok=True)

    # 3/4 Pre-mix complete audio track separately (super fast!)
    print("3/4 Mixing voiceover, Jamendo BGM, sidechain ducking & SFX...", flush=True)
    mixed_audio = work / "mixed_audio.m4a"
    a_inputs = ["-i", str(video_track), "-i", str(vo_final)]
    next_idx = 2
    tragic_expr = "+".join(f"between(t,{ts:.2f},{te:.2f})" for ts, te in tragic_windows)

    af_chain = [
        f"[1:a]apad=whole_dur={total_dur:.3f},asplit=3[vo_main][vo_sc_bgm][vo_sc_foley];",
        "[0:a]volume=0.55[foley_pre];",
        "[foley_pre][vo_sc_foley]sidechaincompress=threshold=0.06:ratio=2.4:attack=50:release=400:makeup=1[foley];",
    ]
    mix_labels = ["[vo_main]", "[foley]"]

    bgm_cut = max(1.0, min(vo_final_dur - 0.25, total_dur - 0.9))
    a_inputs += ["-stream_loop", "-1", "-i", str(bgm_raw)]
    bi = next_idx
    next_idx += 1
    af_chain.append(
        f"[{bi}:a]aresample=48000,atrim=0:{bgm_cut + 0.1:.3f},"
        f"volume='if(gt({tragic_expr},0),0.24,0.45)':eval=frame,"
        f"afade=t=out:st={bgm_cut:.3f}:d=0.08[bgm_pre];"
    )
    af_chain.append("[bgm_pre][vo_sc_bgm]sidechaincompress=threshold=0.06:ratio=2.4:attack=50:release=450:makeup=1[bgm];")
    mix_labels.append("[bgm]")

    boom_times = [0.03, climax_start, bgm_cut]
    for p_start, _ in pauses[:6]:
        if all(abs(p_start - bt) > 2.5 for bt in boom_times):
            boom_times.append(p_start)
    for idx_b, bt in enumerate(boom_times):
        a_inputs += ["-i", str(sfx["boom"])]
        si = next_idx
        next_idx += 1
        dms = max(0, int(bt * 1000))
        af_chain.append(f"[{si}:a]adelay={dms}|{dms},volume=0.38[boom{idx_b}];")
        mix_labels.append(f"[boom{idx_b}]")

    if len(cut_times) > 36:
        step = len(cut_times) / 36.0
        selected_cuts = [cut_times[int(k * step)] for k in range(36)]
    else:
        selected_cuts = cut_times
    for ci, ct in enumerate(selected_cuts):
        a_inputs += ["-i", str(sfx["whoosh"][ci % len(sfx["whoosh"])])]
        si = next_idx
        next_idx += 1
        dms = max(0, int((ct - 0.35) * 1000))
        af_chain.append(f"[{si}:a]adelay={dms}|{dms},volume=0.24[w{ci}];")
        mix_labels.append(f"[w{ci}]")

    a_inputs += ["-i", str(sfx["riser"])]
    si = next_idx
    next_idx += 1
    af_chain.append(f"[{si}:a]adelay={max(0, int((climax_start - 3.0) * 1000))}|{max(0, int((climax_start - 3.0) * 1000))},volume=0.28[riser];")
    mix_labels.append("[riser]")

    for gi, gt in enumerate(cues["gunshot"]):
        a_inputs += ["-i", str(auto_sfx["gunshot"])]
        si = next_idx
        next_idx += 1
        af_chain.append(f"[{si}:a]adelay={int(gt * 1000)}|{int(gt * 1000)},volume=0.30[gun{gi}];")
        mix_labels.append(f"[gun{gi}]")
    for fi, ft in enumerate(cues["fire"]):
        a_inputs += ["-i", str(auto_sfx["fire"])]
        si = next_idx
        next_idx += 1
        af_chain.append(f"[{si}:a]adelay={int(ft * 1000)}|{int(ft * 1000)},volume=0.22[fire{fi}];")
        mix_labels.append(f"[fire{fi}]")
    for ri, rt in enumerate(cues["rumble"]):
        a_inputs += ["-i", str(auto_sfx["rumble"])]
        si = next_idx
        next_idx += 1
        af_chain.append(f"[{si}:a]adelay={int(rt * 1000)}|{int(rt * 1000)},volume=0.26[rum{ri}];")
        mix_labels.append(f"[rum{ri}]")

    af_chain.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=longest:normalize=0,alimiter=limit=0.92:attack=5:release=80[aout]")
    run([
        "ffmpeg", "-y", "-loglevel", "error", *a_inputs,
        "-filter_complex", "".join(af_chain),
        "-map", "[aout]", "-t", f"{total_dur:.3f}",
        "-c:a", "aac", "-b:a", "192k", str(mixed_audio)
    ])

    # 4/4 Final fast video composite with overlays + muxed pre-mixed audio
    print("4/4 Compositing overlays & exporting final MP4...", flush=True)
    scroll_png, hook_png, crimson_png, vig_png = work / "scroll.png", work / "hook.png", work / "crimson.png", work / "vig.png"
    draw_parchment_scroll(scroll_png, args.date_scroll, serif_font, w, h)
    draw_hook_heading(hook_png, args.kicker, args.title, serif_font, w, h)
    draw_crimson_vignette(crimson_png, w, h)
    draw_dark_vignette(vig_png, w, h)

    has_chapter = bool(args.chapter_stat.strip() and args.chapter_label.strip())
    chapter_png = work / "chapter.png"
    if has_chapter:
        draw_chapter_heading(chapter_png, args.chapter_stat, args.chapter_label, serif_font, sans_font, w, h)

    v_inputs = [
        "-i", str(video_track),
        "-i", str(mixed_audio),
        "-i", str(vig_png),
        "-i", str(scroll_png),
        "-loop", "1", "-t", "4.0", "-i", str(hook_png),
        "-i", str(crimson_png),
    ]
    vf_chain = [
        "[4:v]fade=t=out:st=3.4:d=0.5:alpha=1[hook];",
        "[0:v][2:v]overlay=0:0[v0];",
        "[v0][3:v]overlay=0:0[v1];",
        "[v1][hook]overlay=0:0:enable='between(t,0,4.0)'[v2];",
        f"[v2][5:v]overlay=0:0:enable='gt({tragic_expr},0)'[v3];",
    ]
    v_last = "[v3]"

    if has_chapter:
        ch_start, ch_end = total_dur * 0.45, total_dur * 0.45 + 3.4
        v_inputs += ["-loop", "1", "-t", "3.4", "-i", str(chapter_png)]
        vf_chain.append(f"[6:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=2.9:d=0.45:alpha=1,setpts=PTS+{ch_start:.2f}/TB[chap];")
        vf_chain.append(f"{v_last}[chap]overlay=0:0:enable='between(t,{ch_start:.2f},{ch_end:.2f})'[v4];")
        v_last = "[v4]"

    run([
        "ffmpeg", "-y", "-loglevel", "error", *v_inputs,
        "-filter_complex", "".join(vf_chain),
        "-map", v_last, "-map", "1:a:0",
        "-t", f"{total_dur:.3f}",
        "-c:v", "libx264", "-preset", "superfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-movflags", "+faststart",
        str(args.output_file),
    ])
    print("DONE! Turbo @Thekohistani documentary saved:", args.output_file, flush=True)


if __name__ == "__main__":
    main()
