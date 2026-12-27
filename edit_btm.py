import argparse
import glob
import json
import os
import subprocess
import sys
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

BTM_GRADE = (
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


def find_font():
    candidates = [
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Bold.otf",
        "/usr/share/fonts/truetype/ebgaramond/EBGaramond-Bold.ttf",
        "/usr/share/fonts/opentype/ebgaramond/EBGaramond12-Regular.otf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    ]
    for c in candidates:
        if os.path.exists(c):
            return c
    matches = glob.glob("/usr/share/fonts/**/*Garamond*Bold*", recursive=True)
    return matches[0] if matches else "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"


def find_inputs(input_dir):
    files = sorted(Path(input_dir).rglob("*"))
    videos = [f for f in files if f.suffix.lower() in {".mp4", ".mov", ".mkv", ".webm"}]
    audios = [f for f in files if f.suffix.lower() in {".mp3", ".wav", ".m4a", ".aac", ".ogg"}]

    bgm = None
    voice = None
    for a in audios:
        name = a.stem.lower()
        if any(k in name for k in ["bgm", "music", "track", "score", "bg_"]):
            bgm = a
        elif any(k in name for k in ["voice", "vo", "narrat", "audio", "speech"]):
            voice = a

    if voice is None:
        non_bgm = [a for a in audios if a != bgm]
        if non_bgm:
            voice = non_bgm[0]

    if not videos:
        sys.exit("ERROR: Input folder mein koi video clip nahi mila.")
    if not voice:
        sys.exit("ERROR: Input folder mein koi voiceover audio nahi mila.")
    return videos, voice, bgm


def make_hook_overlay(out_png, w, h, title, kicker, font_path):
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    is_vertical = h > w
    title_size = 74 if is_vertical else 84
    kicker_size = 34 if is_vertical else 38
    font_title = ImageFont.truetype(font_path, title_size)
    font_kicker = ImageFont.truetype(font_path, kicker_size)

    y_kicker = 360 if is_vertical else int(h * 0.34)
    kicker_txt = kicker.upper()
    kb = draw.textbbox((0, 0), kicker_txt, font=font_kicker)
    kw = kb[2] - kb[0]
    draw.text(((w - kw) // 2 + 2, y_kicker + 2), kicker_txt, font=font_kicker, fill=(0, 0, 0, 200))
    draw.text(((w - kw) // 2, y_kicker), kicker_txt, font=font_kicker, fill=(230, 46, 61, 255))

    y_rule = y_kicker + kicker_size + 18
    rule_w = 240 if is_vertical else 320
    draw.rectangle([(w - rule_w) // 2, y_rule, (w + rule_w) // 2, y_rule + 3], fill=(200, 30, 43, 255))

    y_title = y_rule + 22
    words = title.upper().split()
    lines, cur = [], ""
    max_w = int(w * 0.78)
    for word in words:
        test = (cur + " " + word).strip()
        if draw.textbbox((0, 0), test, font=font_title)[2] <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)

    for line in lines:
        lb = draw.textbbox((0, 0), line, font=font_title)
        lw = lb[2] - lb[0]
        draw.text(((w - lw) // 2 + 3, y_title + 3), line, font=font_title, fill=(0, 0, 0, 220))
        draw.text(((w - lw) // 2, y_title), line, font=font_title, fill=(255, 255, 255, 255))
        y_title += title_size + 14

    img.save(out_png)


def format_ass_time(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def build_captions_and_pauses(voice_wav, work_dir, w, h):
    """Transcribe voiceover & insert 1.5s breathing pauses every 4 sentences."""
    from faster_whisper import WhisperModel
    model = WhisperModel("base", device="cpu", compute_type="int8")
    segs, _ = model.transcribe(str(voice_wav), vad_filter=True)
    raw_segs = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in segs if s.text.strip()]

    if not raw_segs:
        return voice_wav, [], None

    # Insert 1.5s visual breathing pause after every 4th sentence
    pause_len = 1.5
    pauses = []
    shifted_segs = []
    audio_parts = []
    offset = 0.0
    prev_end = 0.0
    total_raw = get_duration(voice_wav)

    for i, seg in enumerate(raw_segs):
        shifted_segs.append({
            "start": seg["start"] + offset,
            "end": seg["end"] + offset,
            "text": seg["text"],
        })
        if (i + 1) % 4 == 0 and i < len(raw_segs) - 1:
            cut_t = seg["end"]
            part_file = work_dir / f"vo_part_{i}.wav"
            run(["ffmpeg", "-y", "-i", str(voice_wav), "-ss", f"{prev_end:.3f}", "-to", f"{cut_t:.3f}", "-c:a", "pcm_s16le", str(part_file)])
            sil_file = work_dir / f"sil_{i}.wav"
            run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", str(pause_len), "-c:a", "pcm_s16le", str(sil_file)])
            audio_parts.extend([part_file, sil_file])
            pauses.append((cut_t + offset, cut_t + offset + pause_len))
            offset += pause_len
            prev_end = cut_t

    if audio_parts:
        last_part = work_dir / "vo_part_last.wav"
        run(["ffmpeg", "-y", "-i", str(voice_wav), "-ss", f"{prev_end:.3f}", "-to", f"{total_raw:.3f}", "-c:a", "pcm_s16le", str(last_part)])
        audio_parts.append(last_part)
        concat_txt = work_dir / "vo_concat.txt"
        concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in audio_parts))
        final_vo = work_dir / "vo_paced.wav"
        run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c:a", "pcm_s16le", str(final_vo)])
    else:
        final_vo = voice_wav

    # Write archival captions ASS file
    is_vertical = h > w
    font_size = 46 if is_vertical else 52
    margin_v = 700 if is_vertical else 90
    ass_path = work_dir / "captions.ass"
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Archival,EB Garamond,{font_size},&H00F5F5F5,&H0078C9F2,&H99000000,&H99000000,1,0,0,0,100,100,0,0,3,14,0,2,120,120,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    for s in shifted_segs:
        txt = s["text"].replace("\n", " ").replace("{", "").replace("}", "")
        lines.append(f"Dialogue: 0,{format_ass_time(s['start'])},{format_ass_time(s['end'])},Archival,,0,0,0,,{txt}")
    ass_path.write_text(header + "\n".join(lines), encoding="utf-8")
    return final_vo, pauses, ass_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input-dir", required=True)
    parser.add_argument("--output-file", required=True)
    parser.add_argument("--aspect", default="16:9", choices=["16:9", "9:16"])
    parser.add_argument("--title", default="BEHIND THE MONEY")
    parser.add_argument("--kicker", default="DOCUMENTARY")
    args = parser.parse_args()

    w, h = (1920, 1080) if args.aspect == "16:9" else (1080, 1920)
    work = Path("work")
    work.mkdir(exist_ok=True)
    Path(args.output_file).parent.mkdir(parents=True, exist_ok=True)

    videos, voice_raw, bgm_raw = find_inputs(args.input_dir)
    font_path = find_font()

    # 1. Studio Narrator 7-stage voiceover processing
    vo_studio = work / "vo_studio.wav"
    run(["ffmpeg", "-y", "-i", str(voice_raw), "-af", VOICE_FILTER, "-ar", "48000", "-ac", "2", str(vo_studio)])

    # 2. Captions + 1.5s breathing pauses
    try:
        vo_final, pauses, ass_path = build_captions_and_pauses(vo_studio, work, w, h)
    except Exception as e:
        print("Caption/pause step fallback:", e)
        vo_final, pauses, ass_path = vo_studio, [], None

    total_dur = get_duration(vo_final) + 0.8

    # 3. Build 4.0s dynamic beats with BTM color grade + push-in/punch-in
    beat_dur = 4.0
    beat_files = []
    t_cur = 0.0
    idx = 0
    clip_offsets = {v: 0.0 for v in videos}
    clip_durs = {v: get_duration(v) for v in videos}

    while t_cur < total_dur:
        dur = min(beat_dur, total_dur - t_cur)
        if dur < 0.2:
            break
        v = videos[idx % len(videos)]
        start_at = clip_offsets[v] % max(0.5, clip_durs[v] - 0.5)
        clip_offsets[v] += dur

        # Alternate slow push-in (1.0 -> 1.08) and dramatic punch-in (1.12 -> 1.20)
        if idx % 2 == 0:
            z0, z1 = 1.00, 1.08
        else:
            z0, z1 = 1.12, 1.20

        vf = (
            f"fps=30,scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
            f"scale=w='trunc({w}*({z0}+{z1 - z0:.3f}*t/{dur:.3f})/2)*2':"
            f"h='trunc({h}*({z0}+{z1 - z0:.3f}*t/{dur:.3f})/2)*2':eval=frame,"
            f"crop={w}:{h}:'(iw-ow)/2':'(ih-oh)/2',"
            f"{BTM_GRADE}"
        )

        # Dip-to-black curtain if beat starts near a breathing pause
        if any(abs(t_cur - p[0]) < 1.5 for p in pauses):
            vf += ",fade=t=in:st=0:d=0.20"

        beat_out = work / f"beat_{idx:04d}.mp4"
        cmd = ["ffmpeg", "-y", "-stream_loop", "-1", "-ss", f"{start_at:.3f}", "-i", str(v), "-t", f"{dur:.3f}", "-vf", vf]
        if has_audio(v):
            cmd += ["-af", "aresample=48000,afade=t=in:st=0:d=0.14,afade=t=out:st=" + f"{max(0, dur - 0.14):.3f}:d=0.14", "-c:a", "aac", "-ar", "48000", "-ac", "2"]
        else:
            cmd += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo", "-map", "0:v", "-map", "1:a", "-c:a", "aac", "-ar", "48000", "-ac", "2"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p", str(beat_out)]
        run(cmd)
        beat_files.append(beat_out)
        t_cur += dur
        idx += 1

    concat_v = work / "video_concat.txt"
    concat_v.write_text("\n".join(f"file '{b.resolve()}'" for b in beat_files))
    video_track = work / "video_track.mp4"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_v), "-c", "copy", str(video_track)])

    # 4. Frame 0 Hook Title overlay + Archival Captions + 0.60s Outro Fade
    hook_png = work / "hook.png"
    make_hook_overlay(hook_png, w, h, args.title, args.kicker, font_path)

    # Volume ducking expression during breathing pauses
    if pauses:
        cond = "+".join(f"between(t,{p[0]:.2f},{p[1]:.2f})" for p in pauses)
        foley_vol = f"if(gt({cond},0),0.65,0.22)"
        bgm_vol = f"if(gt({cond},0),0.34,0.14)"
    else:
        foley_vol = "0.22"
        bgm_vol = "0.14"

    fade_out_st = max(0.0, total_dur - 0.60)
    inputs = ["-i", str(video_track), "-i", str(vo_final), "-loop", "1", "-t", "3.5", "-i", str(hook_png)]
    fc = [
        f"[2:v]fade=t=out:st=3.0:d=0.5:alpha=1[hook];",
        f"[0:v][hook]overlay=0:0:enable='between(t,0,3.5)'[v1];",
    ]
    if ass_path and ass_path.exists():
        fc.append(f"[v1]ass={ass_path.as_posix()},fade=t=out:st={fade_out_st:.3f}:d=0.60[vout];")
    else:
        fc.append(f"[v1]fade=t=out:st={fade_out_st:.3f}:d=0.60[vout];")

    fc.append(f"[0:a]volume='{foley_vol}':eval=frame[foley];")
    if bgm_raw:
        inputs += ["-stream_loop", "-1", "-i", str(bgm_raw)]
        fc.append(f"[3:a]atrim=0:{total_dur:.3f},volume='{bgm_vol}':eval=frame,afade=t=out:st={fade_out_st:.3f}:d=0.60[bgm];")
        fc.append("[1:a][foley][bgm]amix=inputs=3:duration=longest:normalize=0[aout]")
    else:
        fc.append("[1:a][foley]amix=inputs=2:duration=longest:normalize=0[aout]")

    run([
        "ffmpeg", "-y", *inputs,
        "-filter_complex", "".join(fc),
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{total_dur:.3f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
        str(args.output_file),
    ])
    print("DONE! Saved:", args.output_file)


if __name__ == "__main__":
    main()
