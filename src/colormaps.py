# -*- coding: utf-8 -*-
"""共享色表: 可视化数据标签页 (蓝白水汽 / 红蓝温度 / 黑白云图)

灰度约定 (fy4_decode.render): IR 冷=白 (亮温低 → 灰度高)。
  水汽蓝白: 高灰度(湿) → 白, 低灰度(干) → 深蓝
  温度红蓝: 高灰度(冷) → 蓝, 低灰度(暖) → 红
"""
import numpy as np


def _ramp(stops):
    """等距色标线性插值 → 256×3 LUT。stops: [(r,g,b), ...] 从灰度0到255"""
    xs = np.linspace(0.0, 1.0, len(stops))
    t = np.linspace(0.0, 1.0, 256)
    lut = np.zeros((256, 3), np.uint8)
    for i in range(3):
        lut[:, i] = np.clip(np.interp(t, xs, [s[i] for s in stops]),
                            0, 255).astype(np.uint8)
    return lut


LUTS = {
    "vapor": _ramp([(6, 16, 48), (18, 60, 130), (60, 130, 210),
                    (150, 205, 245), (235, 248, 255)]),
    "temp": _ramp([(195, 35, 35), (240, 165, 60), (245, 235, 225),
                   (70, 160, 225), (40, 60, 180)]),
    "gray": None,        # 黑白: 原样
}


def apply(gray, name):
    """2D 灰度 uint8 → RGB uint8。name ∈ vapor/temp/gray"""
    lut = LUTS.get(name)
    if lut is None:
        return np.dstack([gray] * 3)
    return lut[gray]
