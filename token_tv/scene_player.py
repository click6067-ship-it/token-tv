"""Keep the Collection's original action, timing and Save crop inside a face's own display."""
from PIL import Image

from token_tv import arcade, gif
from token_tv.display import account_label, reading


def play(snapshot, egg, style, layout):
    key = egg.partition('@')[2] if isinstance(egg, str) else egg.key
    row = dict(snapshot['accounts'][key], key=key)
    used, period, old, reset = reading(row)
    value = '--' if used is None else f'{round(used)}%'
    status = period + (' OLD' if old else '')
    tier = egg.partition('@')[0] if isinstance(egg, str) else egg.tier
    compose = layout(style, account_label(row), tier.upper(), value, status, used, old, reset)
    frames = arcade.arcade_frames(snapshot, None, egg)
    for i, frame in enumerate(frames):
        stage = frame.crop((0, 28, 240, 170))
        frames[i] = compose(stage, i / len(frames))
    # One palette for the whole loop, including colours first seen after the intro.
    strip = Image.new('RGB', (120, 120 * len(frames)))
    for i, frame in enumerate(frames):
        strip.paste(frame.resize((120, 120), Image.Resampling.NEAREST), (0, i * 120))
    palette = strip.quantize(colors=128)
    indexed = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in frames]
    for stride in (1, 2, 3, 4, 5, 6, 10):
        if len(frames) % stride:
            continue
        data = gif.encode(indexed[::stride], [arcade.FRAME_MS * stride] * (len(frames) // stride))
        if len(data) <= arcade.BUDGET:
            return data
    raise ValueError('Scene exceeds the clock upload limit')
