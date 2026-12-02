"""Conservative beat-time clip playback mapping for native FLP reconstruction.

This module describes the *audible clip window* rather than blindly copying
content-local note positions. Unsupported sustain across playback seams is
reported as lost instead of inventing equivalent native FL Studio behavior.
"""

from __future__ import annotations

import math

MAX_PLAYBACK_WINDOWS = 4096
MAX_NOTE_WINDOW_CHECKS = 262_144
MAX_EXPANDED_NOTES = 65_536
TOLERANCE = 1e-9


def _skip(clip: dict, count: int, reason: str, *, note_index: int | None = None) -> dict:
    result = {
        "track_id": clip["track_id"],
        "clip": clip["name"],
        "source_notes": count,
        "reasons": [reason],
    }
    if note_index is not None:
        result["source_note_index"] = note_index
    return result


def _playback_windows(clip: dict) -> tuple[list[tuple[float, float, float]], str | None]:
    """Return (content start, content end, output start) for each played window."""
    duration = clip["duration"]
    start = clip["play_start"]
    if not math.isfinite(start) or start < 0:
        return [], "invalid_play_start"
    loop_a, loop_b = clip["loop_start"], clip["loop_end"]
    if loop_a is None and loop_b is None:
        return [(start, start + duration, 0.0)], None
    if loop_a is None or loop_b is None:
        return [], "incomplete_loop_boundary"
    try:
        loop_start, loop_end = float(loop_a), float(loop_b)
    except (TypeError, ValueError, OverflowError):
        return [], "invalid_loop_boundary"
    if (
        not math.isfinite(loop_start)
        or not math.isfinite(loop_end)
        or loop_start < 0
        or loop_end <= loop_start
        or not loop_start <= start < loop_end
    ):
        return [], "invalid_loop_boundary"

    windows = []
    consumed = 0.0
    content_at = start
    for _ in range(MAX_PLAYBACK_WINDOWS):
        length = min(duration - consumed, loop_end - content_at)
        if length <= 0:
            return [], "invalid_loop_boundary"
        windows.append((content_at, content_at + length, consumed))
        consumed += length
        if duration - consumed <= TOLERANCE:
            return windows, None
        content_at = loop_start
    return [], "loop_expansion_limit_exceeded"


def qualified_note_clips(graph: dict) -> tuple[list[dict], list[dict]]:
    """Map eligible note clips to played FLP pattern notes, with source indices.

    One source clip still occupies one Playlist pattern. Its content events may
    be unrolled into many pattern notes when the source loops. Original clip
    and note provenance is retained for source-based receipt verification.
    """
    supported: list[dict] = []
    skipped: list[dict] = []
    track_ids = {track["id"] for track in graph["tracks"]}
    for clip_index, clip in enumerate(graph["clips"]):
        if not clip["notes"]:
            continue
        reasons = []
        if clip["time_unit"] != "beats" or clip["content_time_unit"] != "beats":
            reasons.append("unsupported_time_unit")
        if clip["reference"] is not None:
            reasons.append("clip_reference_not_resolved")
        if clip["nested_clips"]:
            reasons.append("nested_clip_timing_not_resolved")
        if clip["start"] < 0 or clip["duration"] <= 0:
            reasons.append("invalid_clip_window")
        if clip["track_id"] not in track_ids:
            reasons.append("orphan_clip_track")
        if reasons:
            skipped.append(
                {
                    "track_id": clip["track_id"],
                    "clip": clip["name"],
                    "source_notes": len(clip["notes"]),
                    "reasons": reasons,
                }
            )
            continue

        windows, error = _playback_windows(clip)
        if error:
            skipped.append(_skip(clip, len(clip["notes"]), error))
            continue
        if len(windows) * len(clip["notes"]) > MAX_NOTE_WINDOW_CHECKS:
            skipped.append(_skip(clip, len(clip["notes"]), "note_expansion_limit_exceeded"))
            continue

        notes = []
        indices = []
        note_skips = []
        for note_index, note in enumerate(clip["notes"]):
            if (
                note["channel"] != 0
                or note["velocity"] <= 0
                or not math.isfinite(note["time"])
                or not math.isfinite(note["duration"])
                or note["time"] < 0
                or note["duration"] <= 0
            ):
                note_skips.append(
                    _skip(clip, 1, "note_requires_unmapped_semantics", note_index=note_index)
                )
                continue
            note_start = note["time"]
            note_end = note_start + note["duration"]
            encountered = False
            for begin, end, out_start in windows:
                if note_start >= end - TOLERANCE or note_end <= begin + TOLERANCE:
                    continue
                encountered = True
                if note_start < begin - TOLERANCE or note_end > end + TOLERANCE:
                    note_skips.append(
                        _skip(clip, 1, "note_crosses_playback_boundary", note_index=note_index)
                    )
                    continue
                mapped = dict(note)
                mapped["time"] = out_start + max(0.0, note_start - begin)
                if mapped["time"] + mapped["duration"] > clip["duration"] + TOLERANCE:
                    note_skips.append(
                        _skip(clip, 1, "note_exceeds_playback_window", note_index=note_index)
                    )
                    continue
                notes.append(mapped)
                indices.append(note_index)
                if len(notes) > MAX_EXPANDED_NOTES:
                    notes = []
                    indices = []
                    note_skips = [_skip(clip, len(clip["notes"]), "note_expansion_limit_exceeded")]
                    break
            if note_skips and note_skips[-1]["reasons"] == ["note_expansion_limit_exceeded"]:
                break
            if not encountered:
                note_skips.append(_skip(clip, 1, "outside_playback_window", note_index=note_index))
        skipped.extend(note_skips)
        if notes:
            supported.append(
                {
                    "clip": clip,
                    "clip_index": clip_index,
                    "notes": notes,
                    "note_indices": indices,
                }
            )
    return supported, skipped
