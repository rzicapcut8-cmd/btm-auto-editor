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
    "highpass=f=85,"
    "equalizer=f=140:t=q:w=1.3:g=2.0,"
    "equalizer=f=260:t=q:w=1.6:g=-3.0,"
    "equalizer=f=3200:t=q:w=1.1:g=3.2,"
    "equalizer=f=6000:t=q:w=2.0:g=-1.8,"
    "treble=g=2.5:f=10000,"
    "acompressor=threshold=-18dB:ratio=2.8:attack=10:release=120:makeup=3,"
    "loudnorm=I=-14:TP=-1.0:LRA=7"
)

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
BUSINESS_WORDS = {
    "business", "startup", "success", "motivation", "motivational", "inspire", "inspiring",
    "mindset", "growth", "company", "founder", "entrepreneur", "career", "rich", "wealth",
    "money", "profit", "income", "sales", "marketing", "brand", "goal", "goals", "dream",
    "focus", "discipline", "habit", "habits", "work", "hard", "leader", "empire", "finance",
    "invest", "investing", "billion", "dollar", "economy", "karobar", "paisa", "kamyabi", "mehnat"
}

BANNED_BGM_TAGS = {
    "dance", "edm", "electronic", "techno", "house", "club", "party", "dubstep",
    "trance", "disco", "electro", "pop", "hiphop", "hip-hop", "rap", "metal",
    "punk", "funk", "dub", "reggae", "trap", "bass", "rave", "synthpop", "rock"
}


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


def pick_jamendo_profile(mood, title, kicker, script_file):
    mood_map = {
        "Business / Motivational": (["corporate+inspiring", "motivational+piano", "inspiring+acoustic"], "business"),
        "Documentary / Calm": (["ambient+piano", "documentary+calm", "minimal+piano"], "calm"),
        "War / Epic": (["epic+orchestral", "cinematic+orchestral"], "epic"),
        "Dark Mystery": (["dark+ambient", "suspense+piano"], "mystery"),
        "Tragic / Emotional": (["sad+piano", "emotional+strings"], "tragic"),
        "Historical": (["orchestral+classical", "documentary+strings"], "historical"),
        "Money / Thriller": (["corporate+ambient", "tension+piano"], "business"),
    }
    if mood in mood_map:
        return mood_map[mood]

    corpus = f"{title} {kicker} "
    if script_file and script_file.exists():
        corpus += script_file.read_text(encoding="utf-8", errors="ignore")
    words = set(re.findall(r"[a-z]+", corpus.lower()))

    scores = {
        "Business / Motivational": len(words & BUSINESS_WORDS),
        "War / Epic": len(words & WAR_WORDS),
        "Tragic / Emotional": len(words & TRAGIC_WORDS),
        "Dark Mystery": len(words & MYSTERY_WORDS),
    }
    best = max(scores, key=scores.get)
    if scores[best] > 0:
        return mood_map[best]
    return mood_map["Documentary / Calm"]


def fetch_jamendo_bgm(work_dir, client_id, mood, title, kicker, script_file):
    """Fetch a clean instrumental BGM from Jamendo while strictly blocking dance/EDM/pop genres."""
    if not client_id:
        return None
    tag_queries, mood_key = pick_jamendo_profile(mood, title, kicker, script_file)
    print(f"Searching Jamendo BGM | Mood: {mood} ({mood_key}) | Queries: {tag_queries}", flush=True)

    for tag_query in tag_queries + ["piano+ambient", "classical+strings"]:
        params = urllib.parse.urlencode({
            "client_id": client_id,
            "format": "json",
            "limit": 40,
            "include": "musicinfo",
            "vocalinstrumental": "instrumental",
            "fuzzytags": tag_query,
            "order": "popularity_total",
            "audioformat": "mp32",
        })
        url = f"https://api.jamendo.com/v3.0/tracks/?{params}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "KosthaniAutoEditor/2.0"})
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            results = data.get("results", [])
            clean = []
            for r in results:
                if int(r.get("duration", 0)) < 60:
                    continue
                if not (r.get("audiodownload") or r.get("audio")):
                    continue
                mi = r.get("musicinfo") or {}
                if mi.get("vocalinstrumental", "instrumental") != "instrumental":
                    continue
                tags_obj = mi.get("tags") or {}
                all_tags = set(
                    t.lower() for t in (
                        (tags_obj.get("genres") or [])
                        + (tags_obj.get("vartags") or [])
                        + re.findall(r"[a-z]+", r.get("name", "").lower())
                    )
                )
                if all_tags & BANNED_BGM_TAGS:
                    continue
                clean.append(r)

            if not clean:
                print(f"No non-dance tracks for '{tag_query}', trying next...", flush=True)
                continue

            chosen = random.choice(clean[:8])
            dl_url = chosen.get("audiodownload") if chosen.get("audiodownload_allowed") else chosen.get("audio")
            if not dl_url:
                dl_url = chosen.get("audio")
            raw_mp3 = work_dir / "jamendo_bgm_raw.mp3"
            norm_wav = work_dir / "jamendo_bgm.wav"
            mi_tags = (chosen.get("musicinfo") or {}).get("tags") or {}
            print(
                f"Selected Jamendo BGM: '{chosen.get('name')}' by {chosen.get('artist_name')} "
                f"({chosen.get('duration')}s) | Genres: {mi_tags.get('genres', [])}",
                flush=True
            )
            dl_req = urllib.request.Request(dl_url, headers={"User-Agent": "KosthaniAutoEditor/2.0"})
            with urllib.request.urlopen(dl_req, timeout=60) as audio_resp:
                raw_mp3.write_bytes(audio_resp.read())
            run([
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_mp3),
                "-af", "loudnorm=I=-16:TP=-1.5",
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


def generate_soft_fallback_bgm(work_dir, is_motivational=True):
    """Warm, calm piano/pad background score (zero dance/EDM beats)."""
    sr = 48000
    dur = 32.0
    n = int(sr * dur)
    raw_bgm = work_dir / "raw_auto_bgm.wav"
    bgm_wav = work_dir / "auto_bgm_fallback.wav"

    if is_motivational:
        # Warm inspiring C - G - Am - F progression
        chords = [
            (65.41, 130.81, 196.00, [261.63, 329.63, 392.00, 329.63]),
            (98.00, 146.83, 196.00, [293.66, 392.00, 493.88, 392.00]),
            (55.00, 110.00, 164.81, [261.63, 329.63, 440.00, 329.63]),
            (87.31, 130.81, 174.61, [261.63, 349.23, 440.00, 349.23]),
        ]
    else:
        # Somber documentary Dm - Bb - Gm - A
        chords = [
            (73.42, 146.83, 220.00, [293.66, 349.23, 440.00, 349.23]),
            (58.27, 116.54, 174.61, [233.08, 293.66, 349.23, 293.66]),
            (98.00, 146.83, 196.00, [293.66, 392.00, 466.16, 392.00]),
            (55.00, 110.00, 164.81, [220.00, 277.18, 329.63, 277.18]),
        ]

    out, two_pi = [], 2.0 * math.pi
    for i in range(n):
        t = i / sr
        bar_idx = int(t // 4.0) % 4
        bar_t = t % 4.0
        bass_f, low_f, mid_f, arp = chords[bar_idx]
        env_c = min(1.0, bar_t / 0.5) * min(1.0, (4.0 - bar_t) / 0.4)
        pad_l = (math.sin(two_pi * bass_f * t) * 0.28 + math.sin(two_pi * low_f * t) * 0.20 + math.sin(two_pi * mid_f * 1.002 * t) * 0.14) * env_c
        pad_r = (math.sin(two_pi * bass_f * t) * 0.28 + math.sin(two_pi * low_f * 0.998 * t) * 0.20 + math.sin(two_pi * mid_f * 0.998 * t) * 0.14) * env_c
        nt = bar_t % 1.0
        nf = arp[int(bar_t // 1.0) % 4]
        piano = (math.sin(two_pi * nf * t) * 0.26 + math.sin(two_pi * nf * 2.0 * t) * 0.08 * math.exp(-5.0 * nt)) * min(1.0, nt / 0.02) * math.exp(-2.8 * nt)
        out.append(((pad_l + piano) * 0.65, (pad_r + piano) * 0.65))

    write_stereo_wav(raw_bgm, out, sr)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_bgm), "-af", "highpass=f=60,lowpass=f=2800,aecho=0.8:0.86:80|170:0.36|0.20,loudnorm=I=-16:TP=-1.5", "-ar", "48000", "-ac", "2", str(bgm_wav)])
    raw_bgm.unlink(missing_ok=True)
    return bgm_wav


def generate_cinematic_sfx(work_dir):
    sr = 48000
    rng = random.Random(42)
    res = {}

    raw_boom, boom_wav = work_dir / "raw_boom.wav", work_dir / "auto_sfx_boom.wav"
    out, lp = [], 0.0
    for i in range(int(sr * 2.2)):
        t = i / sr
        env = min(1.0, t / 0.015) * math.exp(-2.4 * t)
        phase = 2.0 * math.pi * (38.0 * t + (52.0 / 8.5) * (1.0 - math.exp(-8.5 * t)))
        sub = math.sin(phase) * 0.78 + math.sin(phase * 2.0) * 0.16 * math.exp(-5.0 * t)
        lp = lp * 0.94 + rng.uniform(-1.0, 1.0) * 0.06
        val = (sub + lp * 0.9 * math.exp(-14.0 * t)) * env * 0.80
        out.append((val, val))
    write_stereo_wav(raw_boom, out, sr)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_boom), "-af", "lowpass=f=200,aecho=0.8:0.84:45|95:0.36|0.18,loudnorm=I=-18:TP=-1.5", "-ar", "48000", "-ac", "2", str(boom_wav)])
    raw_boom.unlink(missing_ok=True)
    res["boom"] = boom_wav

    res["whoosh"] = []
    for wi, (wdur, pan_dir, f_peak) in enumerate([(0.70, 1, 0.16), (0.80, -1, 0.12)], 1):
        raw_w, w_wav = work_dir / f"raw_w{wi}.wav", work_dir / f"auto_sfx_whoosh{wi}.wav"
        wout, lp1, lp2 = [], 0.0, 0.0
        for i in range(int(sr * wdur)):
            t = i / sr
            u = t / wdur
            env = math.sin(math.pi * u) ** 2.0
            alpha = 0.014 + f_peak * (math.sin(math.pi * min(1.0, u * 1.05)) ** 2.2)
            lp1 += alpha * (rng.uniform(-1.0, 1.0) - lp1)
            lp2 += (alpha * 0.55) * (lp1 - lp2)
            sig = ((lp1 - lp2 * 0.45) * 1.5 + math.sin(2.0 * math.pi * (55.0 + 55.0 * env) * t) * 0.12) * env
            pan = 0.5 + 0.35 * pan_dir * (2.0 * u - 1.0)
            wout.append((sig * (1.0 - pan) * 1.3, sig * pan * 1.3))
        write_stereo_wav(raw_w, wout, sr)
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_w), "-af", "highpass=f=95,lowpass=f=2200,aecho=0.8:0.8:25:0.18,loudnorm=I=-20:TP=-1.5", "-ar", "48000", "-ac", "2", str(w_wav)])
        raw_w.unlink(missing_ok=True)
        res["whoosh"].append(w_wav)

    raw_r, r_wav = work_dir / "raw_riser.wav", work_dir / "auto_sfx_riser.wav"
    rout, lp, p1, p2 = [], 0.0, 0.0, 0.0
    rdur = 2.8
    for i in range(int(sr * rdur)):
        t = i / sr
        u = t / rdur
        env = (u ** 2.2) * (1.0 if t < rdur - 0.04 else max(0.0, (rdur - t) / 0.04))
        freq = 44.0 + 105.0 * (u ** 2.0)
        p1 += 2.0 * math.pi * freq / sr
        p2 += 2.0 * math.pi * (freq * 1.5) / sr
        lp += (0.012 + 0.18 * (u ** 2.0)) * (rng.uniform(-1.0, 1.0) - lp)
        sig = (math.sin(p1) * 0.36 + math.sin(p2) * 0.20 + lp * 0.75) * env
        rout.append((sig, sig))
    write_stereo_wav(raw_r, rout, sr)
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw_r), "-af", "highpass=f=60,lowpass=f=2600,aecho=0.8:0.85:50|110:0.32|0.18,loudnorm=I=-20:TP=-1.5", "-ar", "48000", "-ac", "2", str(r_wav)])
    raw_r.unlink(missing_ok=True)
    res["riser"] = r_wav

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


def detect_pause_windows(wav_path):
    """Detect natural voiceover pauses (for gentle BGM swells) WITHOUT cutting or muting the voiceover."""
    proc = subprocess.run(
        ["ffmpeg", "-i", str(wav_path), "-af", "silencedetect=noise=-32dB:d=0.6", "-f", "null", "-"],
        stderr=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True
    )
    starts = [float(x) for x in re.findall(r"silence_start:\s*([0-9.]+)", proc.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([0-9.]+)", proc.stderr)]
    windows = [(s, e) for s, e in zip(starts, ends) if (e - s) >= 0.6 and s > 1.0]
    return windows[:40]


def draw_dark_vignette(out_png, w, h):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    px = img.load()
    cx, cy = w / 2.0, h / 2.0
    max_d = math.hypot(cx, cy)
    for y in range(0, h, 8):
        for x in range(0, w, 8):
            d = math.hypot(x - cx, y - cy) / max_d
            a = int(max(0.0, (d - 0.42) / 0.58) ** 1.8 * 105)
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


def render_single_clip(idx, total, v, dur, w, h, work, is_first, is_last):
    vf = f"fps=30,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},{KOHISTANI_GRADE_FAST}"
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

    # 1/4 Master studio voiceover — kept 100% UNCUT & INTACT so it can NEVER mute mid-video!
    print("1/4 Mastering studio voiceover (100% intact, zero splitting)...", flush=True)
    vo_studio = work / "vo_studio.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(voice_raw), "-af", VOICE_FILTER, "-ar", "48000", "-ac", "2", str(vo_studio)])
    vo_dur = get_duration(vo_studio)
    pause_windows = detect_pause_windows(vo_studio)
    print(f"Voiceover duration: {vo_dur:.1f}s | Detected {len(pause_windows)} natural pauses", flush=True)

    clip_durs = [min(8.0, max(0.5, get_duration(v) - 0.05)) for v in videos]
    total_dur = sum(clip_durs)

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
    if not bgm_raw:
        is_mot = args.bgm_mood in {"Business / Motivational", "Money / Thriller", "Auto"}
        bgm_raw = generate_soft_fallback_bgm(work, is_motivational=is_mot)
    print("USING BGM TRACK:", bgm_raw, flush=True)

    # 2/4 Render all clips in parallel
    cut_times, t_acc = [], 0.0
    jobs = []
    for i, (v, dur) in enumerate(zip(videos, clip_durs)):
        jobs.append((i, v, dur, i == 0, i == len(videos) - 1))
        if i < len(videos) - 1:
            cut_times.append(t_acc + dur)
        t_acc += dur

    print(f"2/4 Rendering {len(jobs)} clips in parallel ({os.cpu_count() or 2} CPUs)...", flush=True)
    rendered_map = {}
    with ThreadPoolExecutor(max_workers=max(1, os.cpu_count() or 2)) as ex:
        futs = [
            ex.submit(render_single_clip, i, len(jobs), v, dur, w, h, work, is_f, is_l)
            for (i, v, dur, is_f, is_l) in jobs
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

    # 3/4 Clean, guaranteed audio mix (ZERO asplit/sidechain bugs; voiceover untouched at 100%!)
    print("3/4 Mixing voiceover (100% intact) + soft ducked BGM (9% / 20% pause) + subtle SFX...", flush=True)
    mixed_audio = work / "mixed_audio.m4a"
    a_inputs = ["-i", str(video_track), "-i", str(vo_studio)]
    next_idx = 2

    # Natural clip foley stays gentle underneath voice
    af_chain = [
        "[1:a]volume=1.0[vo];",
        "[0:a]volume=0.18[foley];",
    ]
    mix_labels = ["[vo]", "[foley]"]

    # BGM volume envelope: 0.09 (9%) during voiceover, gently swells to 0.20 (20%) during natural pauses
    bgm_cut = max(1.0, min(vo_dur - 0.15, total_dur - 0.8))
    if pause_windows:
        p_expr = "+".join(f"between(t,{s:.2f},{e:.2f})" for s, e in pause_windows)
        bgm_vol_expr = f"if(gt({p_expr},0),0.20,0.09)"
    else:
        bgm_vol_expr = "0.09"

    a_inputs += ["-stream_loop", "-1", "-i", str(bgm_raw)]
    bi = next_idx
    next_idx += 1
    af_chain.append(
        f"[{bi}:a]aresample=48000,atrim=0:{bgm_cut + 0.1:.3f},"
        f"volume='{bgm_vol_expr}':eval=frame,"
        f"afade=t=out:st={bgm_cut:.3f}:d=0.08[bgm];"
    )
    mix_labels.append("[bgm]")

    # Subtle, balanced SFX (never overpowering)
    climax_start = total_dur * 0.65
    for idx_b, bt in enumerate([0.03, climax_start, bgm_cut]):
        a_inputs += ["-i", str(sfx["boom"])]
        si = next_idx
        next_idx += 1
        dms = max(0, int(bt * 1000))
        af_chain.append(f"[{si}:a]adelay={dms}|{dms},volume=0.28[boom{idx_b}];")
        mix_labels.append(f"[boom{idx_b}]")

    if len(cut_times) > 24:
        step = len(cut_times) / 24.0
        selected_cuts = [cut_times[int(k * step)] for k in range(24)]
    else:
        selected_cuts = cut_times
    for ci, ct in enumerate(selected_cuts):
        a_inputs += ["-i", str(sfx["whoosh"][ci % len(sfx["whoosh"])])]
        si = next_idx
        next_idx += 1
        dms = max(0, int((ct - 0.30) * 1000))
        af_chain.append(f"[{si}:a]adelay={dms}|{dms},volume=0.18[w{ci}];")
        mix_labels.append(f"[w{ci}]")

    a_inputs += ["-i", str(sfx["riser"])]
    si = next_idx
    next_idx += 1
    af_chain.append(f"[{si}:a]adelay={max(0, int((climax_start - 2.8) * 1000))}|{max(0, int((climax_start - 2.8) * 1000))},volume=0.22[riser];")
    mix_labels.append("[riser]")

    af_chain.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0,alimiter=limit=0.92:attack=5:release=80[aout]")
    run([
        "ffmpeg", "-y", "-loglevel", "error", *a_inputs,
        "-filter_complex", "".join(af_chain),
        "-map", "[aout]", "-t", f"{total_dur:.3f}",
        "-c:a", "aac", "-b:a", "192k", str(mixed_audio)
    ])

    # 4/4 Final fast video composite with overlays + muxed audio
    print("4/4 Compositing overlays & exporting final MP4...", flush=True)
    scroll_png, hook_png, vig_png = work / "scroll.png", work / "hook.png", work / "vig.png"
    draw_parchment_scroll(scroll_png, args.date_scroll, serif_font, w, h)
    draw_hook_heading(hook_png, args.kicker, args.title, serif_font, w, h)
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
    ]
    vf_chain = [
        "[4:v]fade=t=out:st=3.4:d=0.5:alpha=1[hook];",
        "[0:v][2:v]overlay=0:0[v0];",
        "[v0][3:v]overlay=0:0[v1];",
        "[v1][hook]overlay=0:0:enable='between(t,0,4.0)'[v2];",
    ]
    v_last = "[v2]"

    if has_chapter:
        ch_start, ch_end = total_dur * 0.45, total_dur * 0.45 + 3.4
        v_inputs += ["-loop", "1", "-t", "3.4", "-i", str(chapter_png)]
        vf_chain.append(f"[5:v]fade=t=in:st=0:d=0.25:alpha=1,fade=t=out:st=2.9:d=0.45:alpha=1,setpts=PTS+{ch_start:.2f}/TB[chap];")
        vf_chain.append(f"{v_last}[chap]overlay=0:0:enable='between(t,{ch_start:.2f},{ch_end:.2f})'[v3];")
        v_last = "[v3]"

    run([
        "ffmpeg", "-y", "-loglevel", "error", *v_inputs,
        "-filter_complex", "".join(vf_chain),
        "-map", v_last, "-map", "1:a:0",
        "-t", f"{total_dur:.3f}",
        "-c:v", "libx264", "-preset", "superfast", "-crf", "22", "-pix_fmt", "yuv420p",
        "-c:a", "copy", "-movflags", "+faststart",
        str(args.output_file),
    ])
    print("DONE! Fixed @Thekohistani video saved:", args.output_file, flush=True)


if __name__ == "__main__":
    main()
