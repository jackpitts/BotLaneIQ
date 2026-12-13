"""Select an observed timeline snapshot near minute 15.

Match-V5 frames are not guaranteed at precisely 900_000 ms. Values such as
900_207 occur in real games. The selected frame is an APPROXIMATION, not an
interpolated or exact observation at 15:00. Never choose data more than 75s
from 15:00; mark the metric missing otherwise.
"""
from __future__ import annotations
import math

TARGET_MS = 900_000
MAX_OFFSET_MS = 75_000


def frame_near_15(frames: list[dict]) -> dict | None:
    candidates = []
    for frame in frames:
        if not isinstance(frame, dict):
            raise ValueError("Frame della timeline non valido.")
        timestamp = frame.get("timestamp")
        if (isinstance(timestamp, bool) or not isinstance(timestamp, (int, float))
                or not math.isfinite(timestamp) or timestamp < 0):
            raise ValueError("Timestamp della timeline non valido.")
        if abs(timestamp - TARGET_MS) <= MAX_OFFSET_MS:
            # In a tie, prefer the earlier snapshot rather than future data.
            candidates.append((abs(timestamp - TARGET_MS), timestamp > TARGET_MS,
                               timestamp, frame))
    return min(candidates, key=lambda x: (x[0], x[1], x[2]))[-1] if candidates else None
