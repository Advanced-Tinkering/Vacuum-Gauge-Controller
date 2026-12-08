"""Dependency-free validation for the on-screen keyboard.

The keyboard edits ordinary text; the existing settings and recording handlers
remain responsible for domain-specific validation and filename sanitization.
"""
from __future__ import annotations

import math


def normalize_numeric_exponent(text: str) -> str:
    """Use the same lowercase scientific e notation as the pressure display."""
    return text.replace("E", "e")


def valid_touch_input(text: str, mode: str) -> bool:
    """Return whether *text* can be submitted using the on-screen keyboard."""
    if mode == "number":
        try:
            return bool(text.strip()) and math.isfinite(float(text.strip()))
        except (ValueError, OverflowError):
            return False
    if mode == "text":
        return bool(text.strip())
    raise ValueError(f"Unsupported keyboard mode: {mode}")
