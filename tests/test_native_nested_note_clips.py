"""One-level DAWproject nested MIDI Clips -> native FLP playback tests.

These tests use independently authored synthetic DAWproject source and a
disposable MIT-licensed native scaffold; no installed FL Studio is launched.
"""

from __future__ import annotations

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


def _note(key=60, time=0.5, duration=0.5):
    return f'<Note key="{key}" time="{time}" duration="{duration}" vel="0.8"/>'


def _child(time, duration, notes, attrs="", notes_attrs=""):
    return (
        f'<Clip time="{time}" duration="{duration}" {attrs}>'
        f"<Notes {notes_attrs}>{notes}</Notes></Clip>"
    )


def _source(tmp_path, inner, *, outer_attrs="", inner_unit="beats"):
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Project version="1.0"><Application name="Synthetic Nested MIDI"/>'
        '<Transport><Tempo unit="bpm" value="120"/>'
        '<TimeSignature numerator="4" denominator="4"/></Transport>'
        '<Structure><Track id="lead" name="Lead" contentType="notes">'
        '<Channel id="lead-channel" role="regular"/></Track></Structure>'
        '<Arrangement><Lanes timeUnit="beats"><Lanes track="lead"><Clips>'
        f'<Clip time="8" duration="8" name="Parent" {outer_attrs}>'
        f'<Clips timeUnit="{inner_unit}">{inner}</Clips>'
        "</Clip></Clips></Lanes></Lanes></Arrangement></Project>"
    )
    path = tmp_path / "nested.dawproject"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.xml", xml)
    return path


def _write_native(tmp_path, source):
    flpkit = pytest.importorskip("flpkit")
    original = source.read_bytes()
    scaffold = TEMPLATE.read_bytes()
    destination = tmp_path / "native-out"
    build_native_flp_from_template(str(source), str(TEMPLATE), str(destination))
    assert source.read_bytes() == original
    assert TEMPLATE.read_bytes() == scaffold
    audit = audit_native_flp_bundle(str(destination), str(source))
    assert audit["verified"] is True
    assert audit["fl_studio_open_verified"] is False
    native = flpkit.read(destination / "reconstructed.flp")
    receipt = json.loads((destination / "native_fidelity_receipt.json").read_text())
    return native, receipt


def test_two_nested_note_clips_keep_child_positions_inside_parent_pattern(tmp_path):
    source = _source(
        tmp_path,
        _child(1, 2, _note(key=60)) + _child(5, 2, _note(key=65, time=1)),
    )
    graph = read_dawproject(str(source))
    assert len(graph["clips"]) == 1
    clip = graph["clips"][0]
    assert len(clip["notes"]) == 2
    assert len(clip["nested_clips"]) == 2
    assert [segment["note_indices"] for segment in clip["nested_note_segments"]] == [[0], [1]]
    qualified, skipped = qualified_note_clips(graph)
    assert not skipped
    assert len(qualified) == 1
    assert [(n["key"], n["time"]) for n in qualified[0]["notes"]] == [(60, 1.5), (65, 6)]
    assert qualified[0]["note_indices"] == [0, 1]
    native, receipt = _write_native(tmp_path, source)
    assert [(p.position, p.length) for p in native.playlist] == [(768, 768)]
    assert sorted((n.key, n.position) for n in native.notes) == [(60, 144), (65, 576)]
    assert receipt["source_notes"] == receipt["exported_notes"] == 2
    assert receipt["source_feature_inventory"]["resolvable_nested_note_envelopes"] == 1
    assert receipt["source_feature_inventory"]["unsupported_nested_envelopes"] == 0
    assert receipt["mapped_feature_inventory"]["native_nested_note_clips"] == 1
    assert receipt["note_status"] == "converted with declared mapping (offline only)"


def test_outer_loop_replays_nested_note_at_multiple_pattern_positions(tmp_path):
    source = _source(
        tmp_path,
        _child(1, 2, _note(key=60)),
        outer_attrs='loopStart="0" loopEnd="4"',
    )
    native, receipt = _write_native(tmp_path, source)
    assert sorted((n.key, n.position) for n in native.notes) == [(60, 144), (60, 528)]
    assert len(native.playlist) == 1
    assert receipt["mapped_clips"][0]["source_note_indices"] == [0, 0]
    assert receipt["source_notes"] == 1
    assert receipt["exported_notes"] == 2


def test_inner_clip_playstart_translates_note_and_accounts_seam_loss(tmp_path):
    source = _source(
        tmp_path,
        _child(
            2,
            3,
            _note(key=61, time=0.75, duration=0.75) + _note(key=60, time=1.5),
            attrs='playStart="1"',
        ),
    )
    native, receipt = _write_native(tmp_path, source)
    assert [(n.key, n.position) for n in native.notes] == [(60, 240)]
    assert receipt["source_notes"] == 2
    assert receipt["exported_notes"] == 1
    assert receipt["note_status"] == "approximated / lossy"
    assert any(
        item["reasons"] == ["nested_note_crosses_playback_boundary"]
        and item.get("source_note_index") == 0
        for item in receipt["skipped"]
    )
    assert receipt["mapped_clips"][0]["source_note_indices"] == [1]


def test_inner_clip_loop_repeats_notes_before_parent_window_mapping(tmp_path):
    source = _source(
        tmp_path,
        _child(
            1,
            6,
            _note(key=62),
            attrs='loopStart="0" loopEnd="2"',
        ),
    )
    native, receipt = _write_native(tmp_path, source)
    assert [(n.key, n.position) for n in native.notes] == [
        (62, 144),
        (62, 336),
        (62, 528),
    ]
    assert receipt["source_notes"] == 1
    assert receipt["exported_notes"] == 3
    assert receipt["mapped_clips"][0]["source_note_indices"] == [0, 0, 0]


@pytest.mark.parametrize(
    "nested",
    [
        '<Clip time="1" duration="2"><Audio sampleRate="44100" channels="2" '
        'duration="2"><File path="audio/sample.wav"/></Audio></Clip>',
        f'<Clip time="1" duration="2" reference="unknown"><Notes>{_note()}</Notes></Clip>',
    ],
)
def test_unsupported_nested_content_is_not_assigned_invented_timing(tmp_path, nested):
    source = _source(tmp_path, nested)
    graph = read_dawproject(str(source))
    assert "nested_note_segments" not in graph["clips"][0]
    qualified, skipped = qualified_note_clips(graph)
    assert qualified == []
    # Audio-only has no MIDI notes; the native note selector does not invent any.
    if graph["clips"][0]["notes"]:
        assert skipped[0]["reasons"] == ["nested_clip_timing_not_resolved"]


def test_nested_note_timeunit_seconds_is_explicitly_unmapped(tmp_path):
    source = _source(
        tmp_path,
        _child(1, 2, _note(), notes_attrs='timeUnit="seconds"'),
    )
    graph = read_dawproject(str(source))
    assert graph["clips"][0]["nested_note_segments"][0]["content_time_unit"] == "seconds"
    qualified, skipped = qualified_note_clips(graph)
    assert qualified == []
    assert skipped[0]["reasons"] == ["unsupported_nested_clip_window"]


def test_nested_note_expansion_budget_is_global_before_publication(tmp_path, monkeypatch):
    source = _source(
        tmp_path,
        _child(1, 6, _note(), attrs='loopStart="0" loopEnd="2"'),
    )
    graph = read_dawproject(str(source))
    monkeypatch.setattr(clip_playback, "MAX_EXPANDED_NOTES", 3)
    with pytest.raises(ValueError, match="call-wide mapped-note budget exceeded"):
        qualified_note_clips(graph)
    pytest.importorskip("flpkit")
    output = tmp_path / "not-published"
    with pytest.raises(ValueError, match="call-wide mapped-note budget exceeded"):
        build_native_flp_from_template(str(source), str(TEMPLATE), str(output))
    assert not output.exists()


def test_nested_note_expansion_scan_budget_is_global(tmp_path, monkeypatch):
    source = _source(
        tmp_path,
        _child(0, 4, _note() + _note(key=61), attrs='loopStart="0" loopEnd="1"'),
    )
    monkeypatch.setattr(clip_playback, "MAX_NOTE_WINDOW_CHECKS", 5)
    with pytest.raises(ValueError, match="call-wide scan budget exceeded"):
        qualified_note_clips(read_dawproject(str(source)))


def test_tampered_nested_mapping_receipt_is_rejected_by_independent_audit(tmp_path):
    source = _source(tmp_path, _child(1, 2, _note()))
    _, receipt = _write_native(tmp_path, source)
    assert receipt["mapped_feature_inventory"]["native_nested_note_clips"] == 1
    receipt["mapped_feature_inventory"]["native_nested_note_clips"] = 0
    output = tmp_path / "native-out"
    (output / "native_fidelity_receipt.json").write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="feature inventory"):
        audit_native_flp_bundle(str(output), str(source))


@pytest.mark.parametrize(
    ("attrs", "notes_attrs"),
    [
        ('enable="false"', ""),
        ('playStop="1"', ""),
        ('fadeInTime="0.25"', ""),
        ("", 'track="some-other-track"'),
    ],
)
def test_muted_truncated_or_rerouted_nested_content_is_not_falsely_mapped(
    tmp_path, attrs, notes_attrs
):
    source = _source(tmp_path, _child(1, 2, _note(), attrs=attrs, notes_attrs=notes_attrs))
    graph = read_dawproject(str(source))
    assert "nested_note_segments" not in graph["clips"][0]
    mapped, skipped = qualified_note_clips(graph)
    assert mapped == []
    assert skipped[0]["reasons"] == ["nested_clip_timing_not_resolved"]


def _compound_child(time, duration, child_clips, *, attrs="", unit="beats"):
    """A child Clip that owns another Clips timeline instead of direct Notes."""
    return (
        f'<Clip time="{time}" duration="{duration}" {attrs}>'
        f'<Clips timeUnit="{unit}">{child_clips}</Clips></Clip>'
    )


def test_two_level_nested_note_clip_maps_actual_native_pattern(tmp_path):
    leaf = _child(2, 3, _note(key=64, time=0.5))
    middle = _compound_child(1, 6, leaf)
    source = _source(tmp_path, middle)
    graph = read_dawproject(str(source))
    tree = graph["clips"][0]["nested_note_segments"]
    assert tree[0]["children"][0]["note_indices"] == [0]
    mapped, skipped = qualified_note_clips(graph)
    assert skipped == []
    assert [(n["key"], n["time"]) for n in mapped[0]["notes"]] == [(64, 3.5)]
    native, receipt = _write_native(tmp_path, source)
    assert [(n.key, n.position) for n in native.notes] == [(64, 336)]
    assert [(p.position, p.length) for p in native.playlist] == [(768, 768)]
    assert receipt["mapped_clips"][0]["source_note_indices"] == [0]
    assert receipt["mapped_feature_inventory"]["native_nested_note_clips"] == 1


def test_three_level_nested_note_clip_keeps_each_relative_offset(tmp_path):
    leaf = _child(0.5, 1, _note(key=70, time=0.25, duration=0.25))
    child2 = _compound_child(1.5, 4, leaf)
    child1 = _compound_child(2, 5, child2)
    source = _source(tmp_path, child1)
    mapped, skipped = qualified_note_clips(read_dawproject(str(source)))
    assert skipped == []
    assert [(n["key"], n["time"]) for n in mapped[0]["notes"]] == [(70, 4.25)]
    native, _ = _write_native(tmp_path, source)
    assert [(n.key, n.position, n.length) for n in native.notes] == [(70, 408, 24)]


def test_recursive_child_and_outer_loop_multiplicity_without_fabricated_sustain(tmp_path):
    leaf = _child(0.5, 1, _note(key=60, time=0.25, duration=0.25))
    middle = _compound_child(1, 4, leaf, attrs='loopStart="0" loopEnd="2"')
    source = _source(tmp_path, middle, outer_attrs='loopStart="0" loopEnd="4"')
    native, receipt = _write_native(tmp_path, source)
    assert sorted(n.position for n in native.notes) == [168, 360, 552, 744]
    assert receipt["source_notes"] == 1
    assert receipt["exported_notes"] == 4
    assert receipt["mapped_clips"][0]["source_note_indices"] == [0, 0, 0, 0]
    assert receipt["note_status"] == "converted with declared mapping (offline only)"


@pytest.mark.parametrize("wrapper_count, supported", [(3, True), (4, False)])
def test_recursion_depth_bound_is_explicit(tmp_path, wrapper_count, supported):
    inner = _child(0, 1, _note(key=67, time=0.25, duration=0.25))
    for _ in range(wrapper_count):
        inner = _compound_child(0, 1, inner)
    source = _source(tmp_path, inner)
    graph = read_dawproject(str(source))
    assert bool(graph["clips"][0].get("nested_note_segments")) is supported
    mapped, skipped = qualified_note_clips(graph)
    if supported:
        assert [(n["key"], n["time"]) for n in mapped[0]["notes"]] == [(67, 0.25)]
        assert skipped == []
    else:
        assert mapped == []
        assert skipped[0]["reasons"] == ["nested_clip_timing_not_resolved"]


def test_mixed_recursive_tree_is_refused_without_partial_note_mapping(tmp_path):
    allowed = _compound_child(0, 2, _child(0, 1, _note()))
    unsupported = (
        '<Clip time="3" duration="1"><Audio channels="2" sampleRate="44100">'
        '<File path="media/example.wav"/></Audio></Clip>'
    )
    graph = read_dawproject(str(_source(tmp_path, allowed + unsupported)))
    assert len(graph["clips"][0]["notes"]) == 1
    assert not graph["clips"][0].get("nested_note_segments")
    assert qualified_note_clips(graph)[0] == []
    assert qualified_note_clips(graph)[1][0]["reasons"] == ["nested_clip_timing_not_resolved"]


@pytest.mark.parametrize(
    ("attrs", "expected"),
    [
        ('enable="false"', "disabled_source_clip"),
        ('playStop="3"', "unsupported_play_stop"),
        ('fadeInTime="0.25"', "unsupported_clip_fade"),
        ('enable="unexpected"', "disabled_source_clip"),
    ],
)
def test_disabled_or_truncated_parent_clips_are_not_exported(tmp_path, attrs, expected):
    graph = read_dawproject(str(_source(tmp_path, _child(0, 1, _note()), outer_attrs=attrs)))
    mapped, skipped = qualified_note_clips(graph)
    assert mapped == []
    assert expected in skipped[0]["reasons"]
    assert skipped[0]["source_notes"] == 1


def test_intermediate_seconds_unit_is_not_interpreted_as_beats(tmp_path):
    leaf = _child(0, 1, _note())
    middle = _compound_child(1, 2, leaf, unit="seconds")
    graph = read_dawproject(str(_source(tmp_path, middle)))
    assert graph["clips"][0]["nested_note_segments"][0]["children"][0]["time_unit"] == "seconds"
    mapped, skipped = qualified_note_clips(graph)
    assert mapped == []
    assert skipped[0]["reasons"] == ["unsupported_nested_clip_window"]


def test_deep_nested_note_seam_loss_has_original_note_index(tmp_path):
    safe = _note(key=60, time=0.25, duration=0.25)
    crosses = _note(key=65, time=0.75, duration=0.5)
    leaf = _child(0, 1, safe + crosses)
    middle = _compound_child(1, 2, leaf)
    source = _source(tmp_path, middle)
    native, receipt = _write_native(tmp_path, source)
    assert [(n.key, n.position) for n in native.notes] == [(60, 120)]
    assert receipt["note_status"] == "approximated / lossy"
    assert receipt["mapped_clips"][0]["source_note_indices"] == [0]
    assert any(
        item["reasons"] == ["nested_note_crosses_playback_boundary"]
        and item.get("source_note_index") == 1
        for item in receipt["skipped"]
    )


def test_recursive_expansion_counts_each_intermediate_note_and_refuses_publish(
    tmp_path, monkeypatch
):
    leaf = _child(0, 1, _note())
    middle = _compound_child(1, 2, leaf)
    source = _source(tmp_path, middle)
    monkeypatch.setattr(clip_playback, "MAX_EXPANDED_NOTES", 2)
    with pytest.raises(ValueError, match="call-wide mapped-note budget exceeded"):
        qualified_note_clips(read_dawproject(str(source)))
    pytest.importorskip("flpkit")
    output = tmp_path / "not-published"
    with pytest.raises(ValueError, match="call-wide mapped-note budget exceeded"):
        build_native_flp_from_template(str(source), str(TEMPLATE), str(output))
    assert not output.exists()
