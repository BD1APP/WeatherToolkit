# -*- coding: utf-8 -*-
"""多帧连续: 逐帧渲染 → GIF 动图编码 (PIL 调色板量化)"""
import os

from PIL import Image


def encode_gif(frames, out_path, delay_ms=300):
    """frames: PIL RGB 图列表 (时间升序) → 无限循环 GIF"""
    if not frames:
        raise ValueError("无可用帧")
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    quanted = [f.convert("RGB").quantize(colors=255) for f in frames]
    quanted[0].save(out_path, format="GIF", save_all=True,
                    append_images=quanted[1:], duration=int(delay_ms),
                    loop=0, disposal=2, optimize=False)
    return out_path


def frame_png(img_np, max_px=900):
    """np 图 → RGB PIL (可选降采样, 供 GIF 帧/预览)"""
    pi = Image.fromarray(img_np)
    if max_px and max(pi.size) > max_px:
        pi.thumbnail((max_px, max_px), Image.LANCZOS)
    return pi.convert("RGB")
