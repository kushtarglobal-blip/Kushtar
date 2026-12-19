# «Утро для облака» — сборка видео

1. `pip install "moviepy>=2.0"` (нужен ffmpeg — MoviePy ставит свой).
2. Положите кадры в `frames/` (png/jpg или видео mp4/mov), озвучку и музыку в `audio/`.
3. Перенесите тайминги из монтажного плана в `montage_plan.json`.
4. `python build_video.py --preview` — быстрый черновик, затем `python build_video.py` — финал 1080p.

Поля сцены: `file`, `start`, `end` (секунды или `мм:сс`), `motion`
(`zoom_in`, `zoom_out`, `pan_left`, `pan_right`, `pan_up`, `pan_down`, `none`),
`transition` (`crossfade`, `fade_from_black`, `cut`), `transition_out` (`fade_to_black`),
`music.duck` — приглушение музыки под голосом; `text` (закадровый текст — на экране делится на предложения; `subtitle_split: false` отключает), `voice`, `voice_offset`, `voice_volume`.
Флаг `--placeholders` подставляет цветные карточки вместо отсутствующих кадров.
