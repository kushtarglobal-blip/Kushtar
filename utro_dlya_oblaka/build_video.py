#!/usr/bin/env python3
"""
Сборка мультфильма «Утро для облака» из кадров по монтажному плану.

Использование:
    pip install "moviepy>=2.0"
    python build_video.py                        # берёт montage_plan.json рядом со скриптом
    python build_video.py --plan my_plan.json    # другой план
    python build_video.py --preview              # быстрый черновик 640x360, 15 fps
    python build_video.py --placeholders         # проверить тайминги, пока нет картинок

Монтажный план (JSON) описывает сцены: файл кадра (картинка или видео),
время начала/конца, движение камеры, переход, субтитр и озвучку.
Пути в плане считаются от папки, где лежит сам план.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from moviepy import (
    AudioFileClip,
    ColorClip,
    CompositeAudioClip,
    CompositeVideoClip,
    ImageClip,
    TextClip,
    VideoClip,
    VideoFileClip,
    afx,
    vfx,
)

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".webm", ".mkv", ".avi"}

# Насколько сильно камера «наезжает» или сдвигается (1.12 = на 12 %).
MOTION_ZOOM = 1.12


# ---------------------------------------------------------------- утилиты

def parse_time(value) -> float:
    """12.5 | '12.5' | '00:12.5' | '01:05' | '00:01:05' -> секунды."""
    if isinstance(value, (int, float)):
        return float(value)
    parts = [float(p) for p in str(value).strip().split(":")]
    seconds = 0.0
    for p in parts:
        seconds = seconds * 60 + p
    return seconds


def warn(msg: str) -> None:
    print(f"  ! {msg}", file=sys.stderr)


def ease(x: float) -> float:
    """Плавный старт и остановка движения камеры."""
    x = min(max(x, 0.0), 1.0)
    return x * x * (3 - 2 * x)


# ---------------------------------------------------------------- кадры

def ken_burns_clip(img: Image.Image, duration: float, size, motion: str) -> VideoClip:
    """Неподвижная картинка с движением камеры: zoom_in, zoom_out,
    pan_left, pan_right, pan_up, pan_down или none."""
    W, H = size
    iw, ih = img.size
    # Окно кадра в координатах исходной картинки при масштабе 1 (cover).
    cover = max(W / iw, H / ih)
    base_w, base_h = W / cover, H / cover

    def window(t: float):
        p = ease(t / duration) if duration > 0 else 0
        z, fx, fy = 1.0, 0.5, 0.5  # зум и положение центра окна (0..1)
        if motion == "zoom_in":
            z = 1 + (MOTION_ZOOM - 1) * p
        elif motion == "zoom_out":
            z = MOTION_ZOOM - (MOTION_ZOOM - 1) * p
        elif motion in ("pan_left", "pan_right", "pan_up", "pan_down"):
            z = MOTION_ZOOM
            d = {"pan_right": (p, 0.5), "pan_left": (1 - p, 0.5),
                 "pan_down": (0.5, p), "pan_up": (0.5, 1 - p)}[motion]
            fx, fy = d
        w, h = base_w / z, base_h / z
        x = (iw - w) * fx
        y = (ih - h) * fy
        return (x, y, x + w, y + h)

    if motion == "none":
        frame = np.array(img.resize((W, H), Image.LANCZOS, box=window(0)))
        return ImageClip(frame, duration=duration)

    def make_frame(t):
        return np.array(img.resize((W, H), Image.BICUBIC, box=window(t)))

    return VideoClip(make_frame, duration=duration)


def video_cover_clip(path: Path, duration: float, size) -> VideoClip:
    """Видеофрагмент, растянутый с обрезкой на весь кадр и подогнанный по длине."""
    W, H = size
    clip = VideoFileClip(str(path))
    scale = max(W / clip.w, H / clip.h)
    clip = clip.resized(scale).cropped(x_center=clip.w * scale / 2, y_center=clip.h * scale / 2,
                                       width=W, height=H)
    if clip.duration >= duration:
        clip = clip.subclipped(0, duration)
    else:  # короче, чем нужно — замораживаем последний кадр
        last = clip.to_ImageClip(t=max(clip.duration - 0.05, 0)).with_duration(duration - clip.duration)
        from moviepy import concatenate_videoclips
        clip = concatenate_videoclips([clip, last])
    return clip.without_audio()


def placeholder_image(scene: dict, size) -> Image.Image:
    """Цветная карточка с номером сцены — чтобы проверить тайминги без картинок."""
    palette = [(135, 206, 235), (255, 214, 153), (186, 230, 186), (230, 190, 230), (255, 182, 193)]
    W, H = size
    img = Image.new("RGB", (W, H), palette[(int(scene.get("id", 0)) - 1) % len(palette)])
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", H // 8)
    except OSError:
        font = ImageFont.load_default()
    label = f"Сцена {scene.get('id', '?')}"
    draw.text((W / 2, H / 2), label, fill=(60, 60, 90), font=font, anchor="mm")
    return img


def make_scene_clip(scene: dict, duration: float, size, base: Path, placeholders: bool) -> VideoClip:
    path = base / scene["file"] if scene.get("file") else None
    motion = scene.get("motion", "none")
    if path is None or not path.exists():
        if not placeholders:
            raise FileNotFoundError(f"Сцена {scene.get('id')}: нет файла кадра {path}. "
                                    "Запустите с --placeholders, чтобы собрать черновик без него.")
        warn(f"сцена {scene.get('id')}: файл не найден, ставлю заглушку")
        return ken_burns_clip(placeholder_image(scene, size), duration, size, motion)

    ext = path.suffix.lower()
    if ext in VIDEO_EXT:
        return video_cover_clip(path, duration, size)
    if ext in IMAGE_EXT:
        return ken_burns_clip(Image.open(path).convert("RGB"), duration, size, motion)
    raise ValueError(f"Неизвестный формат кадра: {path}")


def split_subtitles(text: str, start: float, end: float, lead: float = 0.3) -> list[tuple[str, float, float]]:
    """Делит длинный закадровый текст на предложения и раскладывает их по сцене
    пропорционально длине каждого предложения."""
    parts = [p.strip() for p in re.split(r"(?<=[.!?…])\s+", text.strip()) if p.strip()]
    if len(parts) <= 1:
        return [(text.strip(), start, end - start)]
    t0, t1 = start + lead, end - lead
    total_chars = sum(len(p) for p in parts)
    out, t = [], t0
    for p in parts:
        d = (t1 - t0) * len(p) / total_chars
        out.append((p, t, d))
        t += d
    return out


def make_subtitle(text: str, start: float, duration: float, size, plan: dict) -> TextClip:
    W, H = size
    font_size = int(plan.get("subtitle_size", 56) * H / 1080)
    txt = TextClip(
        font=plan.get("font"),
        text=text,
        font_size=font_size,
        color="white",
        stroke_color="black",
        stroke_width=max(2, font_size // 14),
        method="caption",
        size=(int(W * 0.85), None),
        text_align="center",
        margin=(10, 10),
    )
    fade = min(0.3, duration / 4)
    return (txt.with_start(start)
               .with_duration(duration)
               .with_position(("center", H - txt.h - int(H * 0.06)))
               .with_effects([vfx.CrossFadeIn(fade), vfx.CrossFadeOut(fade)]))


def duck_under_voice(music, windows, level: float, ramp: float):
    """Приглушает музыку до level (0..1) там, где звучит голос, с плавными спадами."""
    def gain(t):
        t = np.asarray(t, dtype=float)
        g = np.ones_like(t)
        for a, b in windows:
            # 1 вне окна, level внутри, линейные переходы длиной ramp по краям
            down = np.clip((t - (a - ramp)) / ramp, 0, 1)
            up = np.clip(((b + ramp) - t) / ramp, 0, 1)
            g = np.minimum(g, 1 - (1 - level) * np.minimum(down, up))
        return g

    def apply(get_frame, t):
        frame = get_frame(t)
        g = gain(t)
        return frame * (g[:, None] if np.ndim(g) and np.ndim(frame) == 2 else g)

    return music.transform(apply, keep_duration=True)


# ---------------------------------------------------------------- сборка

def build(plan_path: Path, out: Path | None, preview: bool, placeholders: bool) -> Path:
    plan = json.loads(plan_path.read_text(encoding="utf-8"))
    base = plan_path.parent
    size = tuple(plan.get("resolution", [1920, 1080]))
    fps = plan.get("fps", 30)
    if preview:
        size, fps = (640, 360), 15

    scenes = sorted(plan["scenes"], key=lambda s: parse_time(s["start"]))
    default_tr = float(plan.get("default_transition", 0.6))
    total = parse_time(scenes[-1]["end"])

    layers, sounds = [], []
    voice_windows: list[tuple[float, float]] = []  # когда звучит голос — для приглушения музыки
    print(f"Сцен: {len(scenes)}, длительность {total:.2f} c, {size[0]}x{size[1]} @ {fps} fps")

    for i, sc in enumerate(scenes):
        start, end = parse_time(sc["start"]), parse_time(sc["end"])
        if end <= start:
            raise ValueError(f"Сцена {sc.get('id')}: конец ({end}) раньше начала ({start})")
        if i > 0 and start > parse_time(scenes[i - 1]["end"]) + 1e-3:
            warn(f"между сценой {scenes[i - 1].get('id')} и {sc.get('id')} пустой промежуток — будет фон")
        if i > 0 and start < parse_time(scenes[i - 1]["end"]) - 1e-3:
            warn(f"сцены {scenes[i - 1].get('id')} и {sc.get('id')} пересекаются по времени")

        # Переход В следующую сцену: текущая «задерживается» под ней на время наплыва,
        # так что точки склеек остаются ровно такими, как в монтажном плане.
        nxt = scenes[i + 1] if i + 1 < len(scenes) else None
        tail = 0.0
        if nxt and nxt.get("transition", "crossfade") == "crossfade":
            tail = float(nxt.get("transition_duration", default_tr))
        duration = end - start + tail

        clip = make_scene_clip(sc, duration, size, base, placeholders)
        tr = sc.get("transition", "crossfade" if i > 0 else "cut")
        tr_d = float(sc.get("transition_duration", default_tr))
        effects = []
        if tr == "crossfade" and i > 0:
            effects.append(vfx.CrossFadeIn(tr_d))
        elif tr == "fade_from_black":
            effects.append(vfx.FadeIn(tr_d))
        if sc.get("transition_out") == "fade_to_black":
            effects.append(vfx.FadeOut(float(sc.get("transition_out_duration", 1.0))))
        if effects:
            clip = clip.with_effects(effects)
        layers.append(clip.with_start(start))
        print(f"  [{sc.get('id')}] {start:6.2f} → {end:6.2f}  {sc.get('file')}  ({sc.get('motion', 'none')}, {tr})")

        # Озвучка: если есть, субтитры синхронизируются по её реальной длине.
        sub_from, sub_to = start, end
        if sc.get("voice"):
            vpath = base / sc["voice"]
            if vpath.exists():
                voice = AudioFileClip(str(vpath))
                v_start = start + float(sc.get("voice_offset", 0.3))
                if v_start + voice.duration > end + tail:
                    warn(f"озвучка сцены {sc.get('id')} ({voice.duration:.1f} c) длиннее сцены — обрежется")
                    voice = voice.subclipped(0, max(end + tail - v_start, 0.1))
                voice_windows.append((v_start, v_start + voice.duration))
                sounds.append(voice.with_effects([afx.MultiplyVolume(float(sc.get("voice_volume", 1.0)))])
                                   .with_start(v_start))
                # текст появляется чуть раньше голоса и держится ~1.5 с после
                sub_from = max(start, v_start - 0.3)
                sub_to = min(end, v_start + voice.duration + 1.5)
            else:
                warn(f"сцена {sc.get('id')}: нет файла озвучки {vpath}, пропускаю")

        if sc.get("text"):
            text = sc["text"].strip().strip("«»\"").strip()
            chunks = (split_subtitles(text, sub_from, sub_to) if sc.get("subtitle_split", plan.get("subtitle_split", True))
                      else [(text, sub_from, sub_to - sub_from)])
            for chunk, c_start, c_dur in chunks:
                layers.append(make_subtitle(chunk, c_start, c_dur, size, plan))

    music_cfg = plan.get("music") or {}
    if music_cfg.get("file"):
        mpath = base / music_cfg["file"]
        if mpath.exists():
            music = AudioFileClip(str(mpath))
            music = (music.with_effects([afx.AudioLoop(duration=total)]) if music.duration < total
                     else music.subclipped(0, total))
            music = music.with_effects([
                afx.MultiplyVolume(float(music_cfg.get("volume", 0.35))),
                afx.AudioFadeIn(float(music_cfg.get("fade_in", 1.5))),
                afx.AudioFadeOut(float(music_cfg.get("fade_out", 2.5))),
            ])
            duck = float(music_cfg.get("duck", 0.45))
            if voice_windows and duck < 1:
                music = duck_under_voice(music, voice_windows, duck,
                                         float(music_cfg.get("duck_ramp", 0.6)))
            sounds.insert(0, music)
        else:
            warn(f"нет файла музыки {mpath}, собираю без неё")

    bg = ColorClip(size, color=tuple(plan.get("background_color", [0, 0, 0])), duration=total)
    video = CompositeVideoClip([bg, *layers], size=size).with_duration(total)
    if sounds:
        video = video.with_audio(CompositeAudioClip(sounds).with_duration(total))

    out = out or base / plan.get("output", "video.mp4")
    if preview:
        out = out.with_name(out.stem + "_preview" + out.suffix)
    video.write_videofile(
        str(out), fps=fps, codec="libx264", audio_codec="aac",
        preset="ultrafast" if preview else "medium",
        ffmpeg_params=["-pix_fmt", "yuv420p", "-crf", "28" if preview else "18"],
        threads=4,
    )
    print(f"Готово: {out}")
    return out


def main() -> None:
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description="Собрать видео из кадров по монтажному плану")
    ap.add_argument("--plan", type=Path, default=here / "montage_plan.json")
    ap.add_argument("--out", type=Path, default=None, help="куда сохранить mp4")
    ap.add_argument("--preview", action="store_true", help="быстрый черновик 640x360")
    ap.add_argument("--placeholders", action="store_true",
                    help="заменить отсутствующие кадры цветными карточками")
    args = ap.parse_args()
    build(args.plan.resolve(), args.out, args.preview, args.placeholders)


if __name__ == "__main__":
    main()
