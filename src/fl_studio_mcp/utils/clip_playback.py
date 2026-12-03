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
MAX_SKIPPED_OCCURRENCES = 65_536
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
    """Map eligible note clips to bounded, played FLP pattern events.

    Every expansion check, emitted note and skipped source occurrence counts
    toward a call-wide budget. A large project cannot bypass the budget by dividing
    its playback windows into many individually permissible clips.
    """
    supported: list[dict] = []
    skipped: list[dict] = []
    track_ids = {track["id"] for track in graph["tracks"]}
    total_window_checks = 0
    total_emitted_notes = 0
    total_intermediate_notes = 0
    total_skipped_occurrences = 0

    def append_skip(record: dict) -> None:
        nonlocal total_skipped_occurrences
        occurrences = record["source_notes"]
        if total_skipped_occurrences + occurrences > MAX_SKIPPED_OCCURRENCES:
            raise ValueError("Native clip playback call-wide loss budget exceeded")
        skipped.append(record)
        total_skipped_occurrences += occurrences

    def nested_note_count(segments: list[dict]) -> int:
        """Count original leaf notes, even when a whole subtree is unsupported."""
        return sum(
            nested_note_count(segment["children"])
            if segment.get("children")
            else len(segment["note_indices"])
            for segment in segments
        )

    def expand_nested(segments: list[dict], clip: dict) -> list[tuple[int, dict]]:
        """Flatten an approved child playback tree bottom-up into parent time."""
        nonlocal total_window_checks, total_intermediate_notes
        flattened = []
        for segment in segments:
            children = segment.get("children")
            source_count = nested_note_count(children) if children else len(segment["note_indices"])
            if (
                segment["time_unit"] != "beats"
                or segment["content_time_unit"] != "beats"
                or segment["start"] < 0
                or segment["duration"] <= 0
            ):
                append_skip(_skip(clip, source_count, "unsupported_nested_clip_window"))
                continue
            windows, error = _playback_windows(segment)
            if error:
                append_skip(_skip(clip, source_count, "nested_" + error))
                continue
            inputs = (
                expand_nested(children, clip)
                if children
                else [(i, clip["notes"][i]) for i in segment["note_indices"]]
            )
            checks = len(windows) * len(inputs)
            if total_window_checks + checks > MAX_NOTE_WINDOW_CHECKS:
                raise ValueError("Native clip playback call-wide scan budget exceeded")
            total_window_checks += checks
            for note_index, note in inputs:
                note_start, note_end = note["time"], note["time"] + note["duration"]
                encountered = False
                for begin, end, local_at in windows:
                    if note_start >= end - TOLERANCE or note_end <= begin + TOLERANCE:
                        continue
                    encountered = True
                    if note_start < begin - TOLERANCE or note_end > end + TOLERANCE:
                        append_skip(
                            _skip(
                                clip,
                                1,
                                "nested_note_crosses_playback_boundary",
                                note_index=note_index,
                            )
                        )
                        continue
                    if total_intermediate_notes + total_emitted_notes >= MAX_EXPANDED_NOTES:
                        raise ValueError(
                            "Native clip playback call-wide mapped-note budget exceeded"
                        )
                    mapped = dict(note)
                    mapped["time"] = segment["start"] + local_at + max(0.0, note_start - begin)
                    flattened.append((note_index, mapped))
                    total_intermediate_notes += 1
                if not encountered:
                    append_skip(
                        _skip(
                            clip,
                            1,
                            "outside_nested_playback_window",
                            note_index=note_index,
                        )
                    )
        return flattened

    for clip_index, clip in enumerate(graph["clips"]):
        if not clip["notes"] and clip["reference"] is None:
            continue
        reasons = []
        if clip["time_unit"] != "beats" or clip["content_time_unit"] != "beats":
            reasons.append("unsupported_time_unit")
        if clip["reference"] is not None and clip.get("reference_resolved_as") != "Notes":
            reasons.append("clip_reference_not_resolved")
        if clip["nested_clips"] and not clip.get("nested_note_segments"):
            reasons.append("nested_clip_timing_not_resolved")
        if clip["start"] < 0 or clip["duration"] <= 0:
            reasons.append("invalid_clip_window")
        controls = clip.get("fade", {})
        if controls.get("enable") not in (None, "true", "1"):
            reasons.append("disabled_source_clip")
        if controls.get("playStop") is not None:
            reasons.append("unsupported_play_stop")
        if any(
            controls.get(name) is not None for name in ("fadeTimeUnit", "fadeInTime", "fadeOutTime")
        ):
            reasons.append("unsupported_clip_fade")
        if clip["track_id"] not in track_ids:
            reasons.append("orphan_clip_track")
        if reasons:
            append_skip(
                {
                    "track_id": clip["track_id"],
                    "clip": clip["name"],
                    "source_notes": len(clip["notes"]),
                    "reasons": reasons,
                }
            )
            continue
        if not clip["notes"]:
            continue

        windows, error = _playback_windows(clip)
        if error:
            append_skip(_skip(clip, len(clip["notes"]), error))
            continue
        nested = clip.get("nested_note_segments")
        entries = expand_nested(nested, clip) if nested else list(enumerate(clip["notes"]))
        checks = len(windows) * len(entries)
        if checks > MAX_NOTE_WINDOW_CHECKS:
            append_skip(_skip(clip, len(clip["notes"]), "note_expansion_limit_exceeded"))
            continue
        if total_window_checks + checks > MAX_NOTE_WINDOW_CHECKS:
            raise ValueError("Native clip playback call-wide scan budget exceeded")
        total_window_checks += checks

        notes = []
        indices = []
        for note_index, note in entries:
            if (
                note["channel"] != 0
                or note["velocity"] <= 0
                or not math.isfinite(note["time"])
                or not math.isfinite(note["duration"])
                or note["time"] < 0
                or note["duration"] <= 0
            ):
                append_skip(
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
                    append_skip(
                        _skip(clip, 1, "note_crosses_playback_boundary", note_index=note_index)
                    )
                    continue
                mapped_time = out_start + max(0.0, note_start - begin)
                if mapped_time + note["duration"] > clip["duration"] + TOLERANCE:
                    append_skip(
                        _skip(clip, 1, "note_exceeds_playback_window", note_index=note_index)
                    )
                    continue
                if total_emitted_notes + total_intermediate_notes >= MAX_EXPANDED_NOTES:
                    raise ValueError("Native clip playback call-wide mapped-note budget exceeded")
                mapped = dict(note)
                mapped["time"] = mapped_time
                notes.append(mapped)
                indices.append(note_index)
                total_emitted_notes += 1
            if not encountered:
                append_skip(_skip(clip, 1, "outside_playback_window", note_index=note_index))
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
