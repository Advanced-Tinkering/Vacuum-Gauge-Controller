"""Small pure helper for fitting a numeric display inside its *actual* viewport."""
from __future__ import annotations
from typing import Callable


def fit_font_pixels(
    text: str,
    available_width: int,
    available_height: int,
    maximum: int,
    measure: Callable[[int, str], tuple[int, int]],
    minimum: int = 12,
) -> int:
    """Largest pixel height whose measured glyphs fit width AND height.

    ``measure(px, text)`` returns (text width, font height). The caller provides
    real Qt font metrics, allowing this function to be unit-tested without Qt.
    """
    maximum = max(minimum, int(maximum))
    if available_width <= 0 or available_height <= 0:
        return minimum
    lower, upper = minimum, maximum
    best = minimum
    while lower <= upper:
        mid = (lower + upper) // 2
        width, height = measure(mid, text)
        if width <= available_width and height <= available_height:
            best = mid
            lower = mid + 1
        else:
            upper = mid - 1
    return best
