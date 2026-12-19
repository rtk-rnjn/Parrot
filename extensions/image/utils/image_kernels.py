# extensions/image/utils/image_kernels.py

from __future__ import annotations

import logging

import numpy as np

logger = logging.getLogger(__name__)

try:
    from numba import njit
except Exception as exc:  # noqa: BLE001
    # Numba is an accelerator; a missing or broken install must not disable images.
    logger.warning("Could not import Numba; using the NumPy bilinear sampler: %s", exc)
    njit = None


def _sample_bilinear_numpy(arr: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Vectorized NumPy fallback for environments without Numba."""
    height, width = arr.shape[:2]
    x = np.clip(xs, 0.0, width - 1.001)
    y = np.clip(ys, 0.0, height - 1.001)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    wx = (x - x0)[..., None].astype(np.float32)
    wy = (y - y0)[..., None].astype(np.float32)
    c00 = arr[y0, x0].astype(np.float32)
    c10 = arr[y0, x1].astype(np.float32)
    c01 = arr[y1, x0].astype(np.float32)
    c11 = arr[y1, x1].astype(np.float32)
    top = c00 * (1.0 - wx) + c10 * wx
    bottom = c01 * (1.0 - wx) + c11 * wx
    return np.clip(np.rint(top * (1.0 - wy) + bottom * wy), 0, 255).astype(np.uint8)


def _sample_bilinear_numba(arr: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Remap an ``(H, W, C)`` uint8 image with bilinear interpolation."""
    height, width, channels = arr.shape
    out_height, out_width = xs.shape
    out = np.empty((out_height, out_width, channels), dtype=np.uint8)
    max_x = np.float32(width - 1.001)
    max_y = np.float32(height - 1.001)

    for row in range(out_height):
        for col in range(out_width):
            x = min(max(np.float32(xs[row, col]), np.float32(0.0)), max_x)
            y = min(max(np.float32(ys[row, col]), np.float32(0.0)), max_y)
            x0 = min(max(int(np.floor(x)), 0), width - 1)
            y0 = min(max(int(np.floor(y)), 0), height - 1)
            x1 = min(x0 + 1, width - 1)
            y1 = min(y0 + 1, height - 1)
            wx = np.float32(x - x0) if x0 != x1 else np.float32(0.0)
            wy = np.float32(y - y0) if y0 != y1 else np.float32(0.0)
            inv_wx = np.float32(1.0) - wx
            inv_wy = np.float32(1.0) - wy

            for channel in range(channels):
                c00 = np.float32(arr[y0, x0, channel])
                c10 = np.float32(arr[y0, x1, channel])
                c01 = np.float32(arr[y1, x0, channel])
                c11 = np.float32(arr[y1, x1, channel])
                top = c00 * inv_wx + c10 * wx
                bottom = c01 * inv_wx + c11 * wx
                value = np.rint(top * inv_wy + bottom * wy)
                value = min(max(value, 0.0), 255.0)
                out[row, col, channel] = np.uint8(value)

    return out


sample_bilinear = _sample_bilinear_numpy if njit is None else njit(cache=True, nogil=True)(_sample_bilinear_numba)
