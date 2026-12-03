"""Native FLP clip playback regression tests: offsets, loops and boundaries."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from fl_studio_mcp.utils import clip_playback
from fl_studio_mcp.utils.clip_playback import qualified_note_clips
from fl_studio_mcp.utils.native_flp_audit import audit_native_flp_bundle
from fl_studio_mcp.utils.native_flp_template import build_native_flp_from_template
from fl_studio_mcp.utils.universal_project import read_dawproject

TEMPLATE = Path(__file__).parent / "fixtures" / "native_flp_scaffold.flp"


def _source(tmp_path, clip_attrs, notes):
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<Project version="1.0">
  <Application name="Original Test Project" version="1" />
  <Transport><Tempo unit="bpm" value="120" />
  <TimeSignature numerator="4" denominator="4" /></Transport>
  <Structure><Track id="lead" name="Lead" contentType="notes">
  <Channel id="lead-ch" role="regular"/></Track></Structure>
  <Arrangement><Lanes timeUnit="beats"><Lanes track="lead"><Clips>
  <Clip time="2" duration="8" name="Phrase" {clip_attrs}>
  <Notes>{notes}</Notes></Clip></Clips></Lanes></Lanes></Arrangement>
</Project>"""
    path = tmp_path / "source.dawproject"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.xml", xml)
    return path


def _note(time, duration=0.5, key=60):
    return f'<Note time="{time}" duration="{duration}" key="{key}" vel="0.8"/>'


def _export(tmp_path, attrs, notes):
    pytest.importorskip("flpkit")
    source = _source(tmp_path, attrs, notes)
    before = source.read_bytes()
    template_sha = hashlib.sha256(TEMPLATE.read_bytes()).hexdigest()
    output = tmp_path / "native-output"
    result = build_native_flp_from_template(str(source), str(TEMPLATE), str(output))
    assert source.read_bytes() == before
    assert hashlib.sha256(TEMPLATE.read_bytes()).hexdigest() == template_sha
    assert result["fl_studio_open_verified"] is False
    audit = audit_native_flp_bundle(str(output), str(source))
    assert audit["verified"] is True
    import flpkit

    native = flpkit.read(output / "reconstructed.flp")
    receipt = json.loads((output / "native_fidelity_receipt.json").read_text())
    return native, receipt, output


def test_nonzero_play_start_maps_content_to_pattern_local_ticks(tmp_path):
    native, receipt, _ = _export(
        tmp_path, 'playStart="1"', _note("1.5", key=60) + _note("4", key=65)
    )
    assert [(n.key, n.position, n.length) for n in native.notes] == [(60, 48, 48), (65, 288, 48)]
    assert [(p.position, p.length) for p in native.playlist] == [(192, 768)]
    assert receipt["mapped_feature_inventory"]["native_offset_note_clips"] == 1
    assert receipt["mapped_feature_inventory"]["native_looped_note_clips"] == 0
    assert receipt["note_status"] == "converted with declared mapping (offline only)"
    assert receipt["mapped_clips"][0]["source_note_indices"] == [0, 1]


def test_looped_clip_unrolls_playback_into_single_native_pattern(tmp_path):
    native, receipt, _ = _export(
        tmp_path,
        'loopStart="0" loopEnd="4"',
        _note("0.5", key=60) + _note("3", key=65),
    )
    # Clip is 8 beats: two 4-beat cycles, one Playlist clip.
    assert sorted((n.key, n.position) for n in native.notes) == sorted(
        [(60, 48), (65, 288), (60, 432), (65, 672)]
    )
    assert len(native.playlist) == 1
    assert receipt["source_notes"] == 2
    assert receipt["exported_notes"] == 4
    assert receipt["mapped_clips"][0]["source_note_indices"] == [0, 0, 1, 1]
    assert receipt["mapped_feature_inventory"]["native_looped_note_clips"] == 1
    assert receipt["note_status"] == "converted with declared mapping (offline only)"


def test_looped_clip_can_resume_from_nonzero_content_offset(tmp_path):
    native, receipt, _ = _export(
        tmp_path,
        'playStart="1" loopStart="0" loopEnd="4"',
        _note("1.5", key=60) + _note("0.25", key=67),
    )
    # First playback window is [1,4] (3 beats), then [0,4], then [0,1].
    assert sorted((n.key, n.position) for n in native.notes) == sorted(
        [(60, 48), (60, 432), (67, 312), (67, 696)]
    )
    assert receipt["mapped_feature_inventory"]["native_offset_note_clips"] == 1
    assert receipt["mapped_feature_inventory"]["native_looped_note_clips"] == 1


def test_boundary_crossing_note_is_accounted_as_loss_not_retriggered(tmp_path):
    native, receipt, _ = _export(
        tmp_path,
        'playStart="1"',
        _note("0.75", duration=0.75, key=61) + _note("1.5", key=60),
    )
    assert [(n.key, n.position) for n in native.notes] == [(60, 48)]
    assert receipt["note_status"] == "approximated / lossy"
    assert any(
        "note_crosses_playback_boundary" in item["reasons"] and item.get("source_note_index") == 0
        for item in receipt["skipped"]
    )


def test_missing_or_invalid_loop_window_refuses_native_output(tmp_path):
    pytest.importorskip("flpkit")
    for attrs in ('loopStart="0"', 'loopStart="3" loopEnd="1"'):
        sample = tmp_path / ("case-" + str(len(list(tmp_path.glob("case-*")))))
        sample.mkdir()
        source = _source(sample, attrs, _note("0.5"))
        graph = read_dawproject(str(source))
        supported, skipped = qualified_note_clips(graph)
        assert not supported
        assert skipped[0]["reasons"][0] in ("incomplete_loop_boundary", "invalid_loop_boundary")
        with pytest.raises(ValueError, match="no eligible note clips"):
            build_native_flp_from_template(
                str(source), str(TEMPLATE), str(sample / "no-native-output")
            )
        assert not (sample / "no-native-output").exists()


def test_loop_expansion_is_resource_bounded_and_does_not_publish(tmp_path):
    pytest.importorskip("flpkit")
    source = _source(tmp_path, 'loopStart="0" loopEnd="1"', _note("0.5"))
    # This source would need many repeats, but the public writer refuses it.
    with zipfile.ZipFile(source, "w") as archive:
        payload = (
            '<Project version="1.0"><Transport><Tempo unit="bpm" value="120"/>'
            '<TimeSignature numerator="4" denominator="4"/></Transport>'
            '<Structure><Track id="lead"/></Structure>'
            '<Arrangement><Lanes timeUnit="beats"><Lanes track="lead"><Clips>'
            '<Clip time="0" duration="1000000" loopStart="0" loopEnd="1">'
            "<Notes>" + _note("0.5", duration=0.1) + "</Notes></Clip>"
            "</Clips></Lanes></Lanes></Arrangement></Project>"
        )
        archive.writestr("project.xml", payload)
    supported, skipped = qualified_note_clips(read_dawproject(str(source)))
    assert supported == []
    assert skipped[0]["reasons"] == ["loop_expansion_limit_exceeded"]
    with pytest.raises(ValueError, match="no eligible note clips"):
        build_native_flp_from_template(str(source), str(TEMPLATE), str(tmp_path / "out"))
    assert not (tmp_path / "out").exists()


def test_native_ppq_refuses_source_notes_that_round_to_zero_ticks(tmp_path):
    pytest.importorskip("flpkit")
    source = _source(tmp_path, "", _note("1.5", duration=0.00001))
    output = tmp_path / "no-native"
    with pytest.raises(ValueError, match="Native PPQ cannot represent positive note"):
        build_native_flp_from_template(str(source), str(TEMPLATE), str(output))
    assert not output.exists()


def test_loop_seam_crossing_note_is_not_falsely_retriggered(tmp_path):
    native, receipt, _ = _export(
        tmp_path,
        'loopStart="0" loopEnd="4"',
        _note("1", key=60) + _note("3.75", duration=1, key=67),
    )
    assert sorted((n.key, n.position) for n in native.notes) == [(60, 96), (60, 480)]
    assert receipt["exported_notes"] == 2
    assert receipt["note_status"] == "approximated / lossy"
    assert (
        sum("note_crosses_playback_boundary" in row["reasons"] for row in receipt["skipped"]) == 2
    )


def test_content_outside_nonlooping_playback_is_not_reconstructed(tmp_path):
    native, receipt, _ = _export(
        tmp_path, 'playStart="3"', _note("1", key=61) + _note("3.5", key=60)
    )
    assert [(n.key, n.position) for n in native.notes] == [(60, 48)]
    assert receipt["mapped_clips"][0]["source_note_indices"] == [1]
    assert receipt["note_status"] == "approximated / lossy"
    assert any(
        row["reasons"] == ["outside_playback_window"] and row.get("source_note_index") == 0
        for row in receipt["skipped"]
    )


def test_native_ppq_refuses_positive_clip_that_rounds_to_zero(tmp_path):
    pytest.importorskip("flpkit")
    source = _source(tmp_path, "", _note("0", duration=0.000001))
    # Reconstruct a very short clip, rather than fabricating zero-length Playlist data.
    with zipfile.ZipFile(source, "w") as archive:
        xml = (
            '<Project version="1.0"><Transport><Tempo unit="bpm" value="120"/>'
            '<TimeSignature numerator="4" denominator="4"/></Transport>'
            '<Structure><Track id="lead"/></Structure>'
            '<Arrangement><Lanes timeUnit="beats"><Lanes track="lead"><Clips>'
            '<Clip time="2" duration="0.00001"><Notes>'
            + _note("0", duration=0.000001)
            + "</Notes></Clip></Clips></Lanes></Lanes></Arrangement></Project>"
        )
        archive.writestr("project.xml", xml)
    output = tmp_path / "reject-zero-duration"
    with pytest.raises(ValueError, match="Native PPQ cannot represent positive clip"):
        build_native_flp_from_template(str(source), str(TEMPLATE), str(output))
    assert not output.exists()


def _many_clips_graph(tmp_path, count, attrs, notes):
    """Create independent source clip identities without loading the FLP backend."""
    graph = read_dawproject(str(_source(tmp_path, attrs, notes)))
    original = graph["clips"][0]
    graph["clips"] = [{**original, "name": f"clip-{i}"} for i in range(count)]
    return graph


def test_call_wide_scan_budget_cannot_be_evaded_by_multiple_clips(tmp_path, monkeypatch):
    graph = _many_clips_graph(tmp_path, 3, "", _note("0.5", key=60) + _note("1.0", key=61))
    monkeypatch.setattr(clip_playback, "MAX_NOTE_WINDOW_CHECKS", 4)
    with pytest.raises(ValueError, match="call-wide scan budget exceeded"):
        qualified_note_clips(graph)


def test_call_wide_emitted_note_budget_prevents_cross_clip_retention(tmp_path, monkeypatch):
    graph = _many_clips_graph(tmp_path, 3, 'loopStart="0" loopEnd="4"', _note("0.5"))
    monkeypatch.setattr(clip_playback, "MAX_EXPANDED_NOTES", 4)
    with pytest.raises(ValueError, match="call-wide mapped-note budget exceeded"):
        qualified_note_clips(graph)


def test_call_wide_loss_budget_includes_skipped_notes(tmp_path, monkeypatch):
    graph = _many_clips_graph(tmp_path, 3, "", _note("99", key=60))
    monkeypatch.setattr(clip_playback, "MAX_SKIPPED_OCCURRENCES", 2)
    with pytest.raises(ValueError, match="call-wide loss budget exceeded"):
        qualified_note_clips(graph)


@pytest.mark.parametrize(
    ("clip_attrs", "reason"),
    [
        ('loopStart="0"', "incomplete_loop_boundary"),
        ('loopStart="4" loopEnd="1"', "invalid_loop_boundary"),
    ],
)
def test_pure_invalid_loop_refusal_does_not_require_flpkit(tmp_path, clip_attrs, reason):
    graph = read_dawproject(str(_source(tmp_path, clip_attrs, _note("0.5"))))
    mapped, skipped = qualified_note_clips(graph)
    assert mapped == []
    assert skipped[0]["reasons"] == [reason]


def test_pure_loop_window_cap_does_not_require_native_backend(tmp_path, monkeypatch):
    graph = read_dawproject(str(_source(tmp_path, 'loopStart="0" loopEnd="1"', _note("0.5"))))
    monkeypatch.setattr(clip_playback, "MAX_PLAYBACK_WINDOWS", 2)
    mapped, skipped = qualified_note_clips(graph)
    assert mapped == []
    assert skipped[0]["reasons"] == ["loop_expansion_limit_exceeded"]


def test_native_writer_refuses_call_wide_note_budget_before_output(tmp_path, monkeypatch):
    pytest.importorskip("flpkit")
    source = _source(tmp_path, 'loopStart="0" loopEnd="4"', _note("0.5", duration=0.25))
    monkeypatch.setattr(clip_playback, "MAX_EXPANDED_NOTES", 1)
    destination = tmp_path / "not-created"
    with pytest.raises(ValueError, match="call-wide mapped-note budget exceeded"):
        build_native_flp_from_template(str(source), str(TEMPLATE), str(destination))
    assert not destination.exists()


def test_skipped_clip_counts_every_source_note_against_global_loss_budget(tmp_path, monkeypatch):
    graph = read_dawproject(
        str(_source(tmp_path, 'reference="unresolved"', _note("0.5") + _note("1.5") + _note("2.5")))
    )
    monkeypatch.setattr(clip_playback, "MAX_SKIPPED_OCCURRENCES", 2)
    with pytest.raises(ValueError, match="call-wide loss budget exceeded"):
        qualified_note_clips(graph)
