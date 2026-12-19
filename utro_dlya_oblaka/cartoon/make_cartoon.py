#!/usr/bin/env python3
"""
Мультфильм «Утро для облака»: говорящие облака.

Персонажи рисуются кодом (PIL): пушистое тело из «клубов», глаза с бликами,
моргание, взгляд на собеседника, рот открывается по громкости реплики
(липсинк по огибающей звука), покачивание и «дыхание». Фоны — готовые кадры
из ../frames, капли во 2-й сцене — частицы.

    python make_cartoon.py            # 1920x1080, 30 fps
    python make_cartoon.py --preview  # 960x540, 15 fps, быстро
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from build_video import duck_under_voice, ken_burns_clip  # noqa: E402

from moviepy import AudioFileClip, CompositeAudioClip, VideoClip, afx  # noqa: E402

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
SR = 44100


# ================================================================ персонажи

@dataclass
class Character:
    name: str
    color_top: tuple
    color_bottom: tuple
    outline: tuple
    width: float                       # ширина тела в долях ширины кадра
    puffs: list                        # (cx, cy, r) в долях ширины тела
    eye_y: float = 0.50                # положение лица в долях высоты спрайта
    eye_dx: float = 0.13
    eye_r: float = 0.055
    eyelid: float = 0.0                # 0..1 — «добрый прищур» сверху
    eyebrows: bool = False
    mustache: bool = False
    mouth_y: float = 0.66
    mouth_w: float = 0.10
    cheek_color: tuple = (255, 150, 170)
    name_color: tuple = (255, 255, 255)
    bob_period: float = 3.2
    bob_phase: float = 0.0
    _sprite_cache: dict = field(default_factory=dict, repr=False)

    # ---------- тело (кэшируется: зависит только от размера)
    def body(self, W: int) -> Image.Image:
        if W in self._sprite_cache:
            return self._sprite_cache[W]
        bw = int(self.width * W)
        ss = 2                                         # суперсэмплинг
        w = bw * ss
        ys = [cy - r for _, cy, r in self.puffs] + [cy + r for _, cy, r in self.puffs]
        top, bot = min(ys), max(ys)
        h = int((bot - top) * w) + 8 * ss
        pad = 6 * ss
        mask = Image.new("L", (w + 2 * pad, h + 2 * pad), 0)
        d = ImageDraw.Draw(mask)
        for cx, cy, r in self.puffs:
            x, y, rr = cx * w + pad, (cy - top) * w + pad + 4 * ss, r * w
            d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(1.2 * ss))

        # вертикальный градиент + мягкая тень снизу
        gh = mask.size[1]
        grad = np.linspace(0, 1, gh)[:, None]
        top_c, bot_c = np.array(self.color_top, float), np.array(self.color_bottom, float)
        col = top_c * (1 - grad[..., None]) + bot_c * grad[..., None]
        col = np.repeat(col, mask.size[0], axis=1)
        shade = np.array(mask.filter(ImageFilter.GaussianBlur(14 * ss)).transform(
            mask.size, Image.AFFINE, (1, 0, 0, 0, 1, -10 * ss)), float) / 255
        col = col * (0.86 + 0.14 * shade[..., None])
        rgb = Image.fromarray(np.clip(col, 0, 255).astype(np.uint8))

        # контур: расширенная маска минус маска
        edge = mask.filter(ImageFilter.MaxFilter(2 * (2 * ss) + 1))
        sprite = Image.new("RGBA", mask.size, self.outline + (0,))
        sprite.putalpha(edge)
        fill = rgb.convert("RGBA")
        fill.putalpha(mask)
        sprite = Image.alpha_composite(sprite, fill)
        sprite = sprite.resize((sprite.width // ss, sprite.height // ss), Image.LANCZOS)
        self._sprite_cache[W] = sprite
        return sprite

    # ---------- лицо (рисуется каждый кадр)
    def draw_face(self, size, look: tuple, eyes_open: float, mouth_open: float,
                  happy: float = 0.0) -> Image.Image:
        ss = 3
        w, h = size[0] * ss, size[1] * ss
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        cx, ey = w / 2, h * self.eye_y
        er = self.eye_r * w
        ink = (58, 52, 82, 255)

        # щёчки
        for sx in (-1, 1):
            x = cx + sx * (self.eye_dx * w + er * 0.9)
            y = ey + er * 1.55
            d.ellipse((x - er * 0.8, y - er * 0.45, x + er * 0.8, y + er * 0.45),
                      fill=self.cheek_color + (110,))

        # глаза
        for sx in (-1, 1):
            x = cx + sx * self.eye_dx * w
            if eyes_open < 0.15:                     # закрыты: дуга-«улыбка»
                d.arc((x - er, ey - er * 0.6, x + er, ey + er * 0.9), 200, 340,
                      fill=ink, width=int(er * 0.28))
                continue
            ry = er * 1.15 * eyes_open
            d.ellipse((x - er, ey - ry, x + er, ey + ry), fill=ink)
            px, py = look[0] * er * 0.35, look[1] * er * 0.3
            hr = er * 0.38                           # блики
            d.ellipse((x + px - hr * 0.2 - er * 0.25, ey + py - hr - ry * 0.35,
                       x + px + hr * 1.6 - er * 0.25, ey + py + hr * 0.8 - ry * 0.35),
                      fill=(255, 255, 255, 255))
            d.ellipse((x + px + er * 0.25, ey + py + ry * 0.3,
                       x + px + er * 0.5, ey + py + ry * 0.3 + er * 0.25),
                      fill=(255, 255, 255, 220))
            if self.eyelid > 0:                       # добрый прищур
                lid = ey - ry + 2 * ry * self.eyelid
                d.rectangle((x - er * 1.2, ey - ry - er, x + er * 1.2, lid),
                            fill=self.color_top + (255,))
                d.arc((x - er * 1.05, lid - er * 0.5, x + er * 1.05, lid + er * 0.5),
                      180, 360, fill=ink, width=int(er * 0.18))
            if self.eyebrows:                          # пушистые брови
                for k in range(4):
                    bx = x - er * 0.9 + k * er * 0.6
                    by = ey - er * 1.75 - (1.5 - abs(k - 1.5)) * er * 0.12
                    r = er * 0.42
                    d.ellipse((bx - r, by - r, bx + r, by + r), fill=(255, 255, 255, 255),
                              outline=(215, 220, 235, 255), width=ss)

        # рот
        my = h * self.mouth_y
        mw = self.mouth_w * w
        if mouth_open < 0.08:
            curve = mw * (0.35 + 0.25 * happy)
            d.arc((cx - mw / 2, my - curve, cx + mw / 2, my + curve), 15, 165,
                  fill=ink, width=int(er * 0.22))
        else:
            mh = mw * (0.18 + 0.75 * mouth_open)
            mww = mw * (0.75 + 0.2 * mouth_open)
            d.chord((cx - mww / 2, my - mh * 0.45, cx + mww / 2, my + mh), 0, 360,
                    fill=(120, 40, 60, 255), outline=ink, width=int(er * 0.16))
            tr = mww * 0.28                            # язычок
            d.ellipse((cx - tr, my + mh * 0.55 - tr * 0.5, cx + tr, my + mh * 0.95),
                      fill=(240, 120, 140, 255))
        if self.mustache:                             # усы-облачка над ртом
            for sx in (-1, 1):
                for k in range(3):
                    r = mw * (0.26 - k * 0.05)
                    x = cx + sx * (r * 0.6 + k * mw * 0.3)
                    y = my - mw * 0.22 + k * mw * 0.05
                    d.ellipse((x - r, y - r * 0.8, x + r, y + r * 0.8),
                              fill=(255, 255, 255, 255), outline=(215, 220, 235, 255), width=ss)
        return layer.resize(size, Image.LANCZOS)


PUSHINKA = Character(
    name="Пушинка",
    color_top=(255, 252, 253), color_bottom=(246, 214, 232), outline=(226, 170, 205),
    width=0.24,
    puffs=[(0.50, 0.30, 0.22), (0.30, 0.40, 0.17), (0.70, 0.40, 0.18), (0.15, 0.52, 0.13),
           (0.85, 0.52, 0.13), (0.38, 0.55, 0.19), (0.62, 0.55, 0.19), (0.50, 0.47, 0.22)],
    eye_y=0.46, eye_dx=0.11, eye_r=0.05, mouth_y=0.64, mouth_w=0.11,
    name_color=(255, 196, 222), bob_period=2.6,
)

DEDUSHKA = Character(
    name="Дедушка Облако",
    color_top=(250, 251, 255), color_bottom=(200, 208, 230), outline=(160, 172, 205),
    width=0.36,
    puffs=[(0.42, 0.26, 0.20), (0.62, 0.24, 0.18), (0.25, 0.38, 0.17), (0.80, 0.36, 0.16),
           (0.10, 0.52, 0.11), (0.92, 0.50, 0.10), (0.35, 0.55, 0.20), (0.65, 0.55, 0.20),
           (0.50, 0.45, 0.24), (0.20, 0.58, 0.13), (0.82, 0.58, 0.13)],
    eye_y=0.43, eye_dx=0.10, eye_r=0.036, eyelid=0.35, eyebrows=True, mustache=True,
    mouth_y=0.66, mouth_w=0.10, cheek_color=(255, 170, 170),
    name_color=(190, 215, 255), bob_period=4.2, bob_phase=1.3,
)
CAST = {"pushinka": PUSHINKA, "dedushka": DEDUSHKA}


# ================================================================ звук и липсинк

def load_line(path: Path):
    clip = AudioFileClip(str(path))
    arr = clip.to_soundarray(fps=SR)
    mono = arr.mean(axis=1) if arr.ndim == 2 else arr
    return clip, mono


def mouth_envelope(mono: np.ndarray, fps: int) -> np.ndarray:
    """Открытость рта 0..1 на каждый видеокадр реплики."""
    hop = SR // fps
    n = len(mono) // hop + 1
    rms = np.array([np.sqrt(np.mean(mono[i * hop:(i + 1) * hop] ** 2) + 1e-12) for i in range(n)])
    ref = np.percentile(rms, 92) + 1e-9
    raw = np.clip((rms / ref - 0.12) / 0.88, 0, 1) ** 0.75
    out, v = np.zeros_like(raw), 0.0
    for i, x in enumerate(raw):                      # быстрое открытие, мягкое закрытие
        v = v + (x - v) * (0.75 if x > v else 0.45)
        out[i] = v
    # лёгкое «дрожание», чтобы рот не застывал на длинных гласных
    wob = 0.15 * np.sin(np.arange(n) * 2 * math.pi * 7.5 / fps)
    return np.clip(out * (1 + wob), 0, 1)


# ================================================================ капли

def drop_sprite(r: int) -> Image.Image:
    ss = 4
    s = Image.new("RGBA", (r * 2 * ss, r * 3 * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(s)
    R = r * ss
    d.ellipse((0, R, 2 * R, 3 * R), fill=(170, 215, 255, 230), outline=(110, 160, 230, 255), width=ss)
    d.polygon([(R * 0.25, R * 1.6), (R, 0), (R * 1.75, R * 1.6)], fill=(170, 215, 255, 230))
    d.ellipse((R * 0.45, R * 1.5, R * 0.85, R * 2.0), fill=(255, 255, 255, 240))
    return s.resize((r * 2, r * 3), Image.LANCZOS)


# ================================================================ сборка таймлайна

def build_timeline(plan: dict, fps: int):
    t = 0.0
    scenes, lines = [], []
    xf = plan.get("crossfade", 1.0)
    for si, sc in enumerate(plan["scenes"]):
        s_start = t
        t += sc.get("lead", 1.5)
        for ln in sc["lines"]:
            clip, mono = load_line(HERE / ln["voice"])
            t += ln.get("pause_before", 0.0)
            lines.append(dict(ln, scene=si, start=t, end=t + clip.duration,
                              clip=clip, env=mouth_envelope(mono, fps)))
            t += clip.duration + plan.get("gap", 0.45)
        t += sc.get("tail", 2.0)
        scenes.append(dict(sc, start=s_start, end=t))
        t -= xf                                        # следующая сцена наплывает
    total = scenes[-1]["end"]
    return scenes, lines, total


# ================================================================ рендер

def render(preview: bool):
    plan = json.loads((HERE / "dialogue.json").read_text(encoding="utf-8"))
    W, H = (960, 540) if preview else (1920, 1080)
    fps = 15 if preview else 30
    scenes, lines, total = build_timeline(plan, fps)
    print(f"Длительность {total:.1f} с, реплик {len(lines)}")
    for ln in lines:
        print(f"  {ln['start']:6.2f}–{ln['end']:6.2f}  {CAST[ln['who']].name}: {ln['text']}")

    # фоны с медленным движением камеры
    for sc in scenes:
        img = Image.open(HERE.parent / sc["background"]).convert("RGB")
        sc["bg"] = ken_burns_clip(img, sc["end"] - sc["start"], (W, H), sc.get("motion", "zoom_in"))

    # капли (сцена с drops: true)
    rng = random.Random(7)
    drops = []
    drop_imgs = [drop_sprite(max(4, int(r * W / 1920))) for r in (9, 12, 15)]
    for si, sc in enumerate(scenes):
        if not sc.get("drops"):
            continue
        burst = [(ln["start"], ln["end"] + 1.5) for ln in lines if ln["scene"] == si and ln.get("burst")]
        tt = sc["start"] + 2.0
        while tt < sc["end"] - 1.0:
            rate = 7 if any(a <= tt <= b for a, b in burst) else 2.2
            drops.append(dict(t0=tt, scene=si, dx=rng.uniform(-0.09, 0.09), img=rng.randrange(3),
                              v=rng.uniform(0.16, 0.26), sway=rng.uniform(0.004, 0.012),
                              ph=rng.uniform(0, 6.28)))
            tt += rng.expovariate(rate)

    font = ImageFont.truetype(FONT, int(44 * H / 1080))
    font_name = ImageFont.truetype(FONT, int(40 * H / 1080))

    def speaking(t):
        for ln in lines:
            if ln["start"] <= t <= ln["end"]:
                return ln
        return None

    def scene_frame(si: int, t: float) -> Image.Image:
        sc = scenes[si]
        lt = t - sc["start"]
        frame = Image.fromarray(sc["bg"].get_frame(min(lt, sc["bg"].duration - 1e-3)))
        frame = frame.convert("RGBA")
        cur = speaking(t)
        cur = cur if cur and cur["scene"] == si else None

        # капли — позади персонажей
        for dr in drops:
            if dr["scene"] != si or t < dr["t0"]:
                continue
            age = t - dr["t0"]
            src = sc["chars"]["pushinka"]
            x = (src[0] + dr["dx"] + dr["sway"] * math.sin(age * 3 + dr["ph"])) * W
            y = (src[1] + 0.08 + dr["v"] * age + 0.05 * age * age) * H
            if y > H + 20:
                continue
            im = drop_imgs[dr["img"]]
            a = min(1.0, age * 3)
            if a < 1:
                im = im.copy()
                im.putalpha(im.getchannel("A").point(lambda p, a=a: int(p * a)))
            frame.alpha_composite(im, (int(x - im.width / 2), int(y)))

        # персонажи
        pos = sc["chars"]
        for key, (fx, fy) in pos.items():
            ch = CAST[key]
            other = [k for k in pos if k != key]
            body = ch.body(W)
            talking = cur is not None and cur["who"] == key
            mo = 0.0
            if talking:
                i = int((t - cur["start"]) * fps)
                mo = float(cur["env"][min(i, len(cur["env"]) - 1)])
            # взгляд: на говорящего / на собеседника / вниз
            if cur and not talking:
                tx = pos[cur["who"]][0] - fx
            elif other:
                tx = pos[other[0]][0] - fx
            else:
                tx = 0
            look_y = sc.get("look_down", 0.0)
            look = (float(np.clip(tx * 6, -1, 1)), look_y)
            # моргание и сон
            eyes = 1.0
            sleep_until = sc.get("sleep_until", {}).get(key)
            if sleep_until is not None:
                wake = sc["start"] + sleep_until if sleep_until >= 0 else None
                first = next((ln["start"] for ln in lines if ln["scene"] == si and ln["who"] == key), None)
                wake = first + 0.9 if first is not None else wake
                if t < wake - 0.6:
                    eyes = 0.0
                elif t < wake:
                    eyes = (t - (wake - 0.6)) / 0.6
            blink_ph = (t + ch.bob_phase * 1.7) % 3.7
            if blink_ph < 0.13:
                eyes = min(eyes, 0.05)
            happy = 1.0 if cur is None else 0.5
            face = ch.draw_face(body.size, look, eyes, mo, happy)
            spr = body.copy()
            spr.alpha_composite(face)
            # «дыхание», покачивание, подпрыгивание при речи
            breathe = math.sin(2 * math.pi * t / ch.bob_period + ch.bob_phase)
            sx = 1 + 0.018 * breathe + 0.03 * mo
            sy = 1 - 0.018 * breathe + 0.045 * mo
            spr = spr.resize((int(spr.width * sx), int(spr.height * sy)), Image.BICUBIC)
            bob = 0.012 * H * math.sin(2 * math.pi * t / (ch.bob_period * 1.3) + ch.bob_phase)
            lean = (0.008 * W * np.sign(tx)) if talking else 0
            x = fx * W - spr.width / 2 + lean
            y = fy * H - spr.height / 2 + bob - (0.01 * H * mo if talking else 0)
            # мягкая тень-свечение
            frame.alpha_composite(spr, (int(x), int(y)))

            if sleep_until is not None and eyes == 0.0:      # «з-з-з»
                zf = ImageFont.truetype(FONT, int(34 * H / 1080))
                dz = ImageDraw.Draw(frame)
                for k in range(3):
                    p = ((t * 0.5 + k / 3) % 1)
                    dz.text((x + spr.width * (0.75 + 0.15 * p), y - p * 0.12 * H),
                            "z" if k % 2 else "Z", font=zf,
                            fill=(90, 80, 140, int(255 * (1 - p))))
        return frame

    def subtitle(frame: Image.Image, t: float):
        cur = speaking(t + 0.15)
        if not cur:
            return
        ch = CAST[cur["who"]]
        d = ImageDraw.Draw(frame)
        name = ch.name + ": "
        nw = d.textlength(name, font=font_name)
        maxw = W * 0.88
        # перенос по словам: первая строка начинается с имени
        rows, row = [], ""
        for word in cur["text"].split():
            test = (row + " " + word).strip()
            limit = maxw - (nw if not rows else 0)
            if row and d.textlength(test, font=font) > limit:
                rows.append(row)
                row = word
            else:
                row = test
        rows.append(row)
        lh = int(56 * H / 1080)
        st = max(2, int(3 * H / 1080))
        y0 = H - int(50 * H / 1080) - lh * len(rows)
        for i, r in enumerate(rows):
            rw = d.textlength(r, font=font) + (nw if i == 0 else 0)
            x = (W - rw) / 2
            if i == 0:
                d.text((x, y0 + 3), name, font=font_name, fill=ch.name_color,
                       stroke_width=st, stroke_fill=(30, 25, 50))
                x += nw
            d.text((x, y0 + i * lh), r, font=font, fill="white", stroke_width=st, stroke_fill=(30, 25, 50))

    def make_frame(t):
        idx = [i for i, sc in enumerate(scenes) if sc["start"] <= t < sc["end"]] or [len(scenes) - 1]
        if len(idx) == 2:                               # наплыв между сценами
            a = scene_frame(idx[0], t)
            b = scene_frame(idx[1], t)
            k = (t - scenes[idx[1]]["start"]) / (scenes[idx[0]]["end"] - scenes[idx[1]]["start"])
            frame = Image.blend(a, b, float(np.clip(k, 0, 1)))
        else:
            frame = scene_frame(idx[0], t)
        subtitle(frame, t)
        rgb = np.array(frame.convert("RGB"), dtype=np.float32)
        fade = min(1.0, t / 1.5, (total - t) / 2.5)    # из чёрного / в чёрное
        return (rgb * max(fade, 0)).astype(np.uint8)

    video = VideoClip(make_frame, duration=total)

    # звук: реплики + музыка с приглушением под голосом
    sounds, windows = [], []
    for ln in lines:
        sounds.append(ln["clip"].with_start(ln["start"]))
        windows.append((ln["start"], ln["end"]))
    music_cfg = plan.get("music", {})
    mp = HERE.parent / music_cfg.get("file", "audio/music.mp3")
    if mp.exists():
        m = AudioFileClip(str(mp))
        m = m.with_effects([afx.AudioLoop(duration=total)]) if m.duration < total else m.subclipped(0, total)
        m = m.with_effects([afx.MultiplyVolume(music_cfg.get("volume", 0.3)),
                            afx.AudioFadeIn(1.5), afx.AudioFadeOut(3.0)])
        m = duck_under_voice(m, windows, music_cfg.get("duck", 0.4), 0.4)
        sounds.insert(0, m)
    video = video.with_audio(CompositeAudioClip(sounds).with_duration(total))

    out = HERE / ("pushinka_preview.mp4" if preview else plan.get("output", "pushinka.mp4"))
    video.write_videofile(str(out), fps=fps, codec="libx264", audio_codec="aac",
                          preset="ultrafast" if preview else "medium",
                          ffmpeg_params=["-pix_fmt", "yuv420p", "-crf", "26" if preview else "18"],
                          threads=4, logger=None)
    print(f"Готово: {out}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    render(ap.parse_args().preview)
