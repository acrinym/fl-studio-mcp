"""DAWproject linked Notes timelines: verified source IDs and native FLP playback."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from fl_studio_mcp.utils.clip_playback import qualified_note_clips
from fl_studio_mcp.utils.native_flp_audit import audit_native_flp_bundle
from fl_studio_mcp.utils.native_flp_template import build_native_flp_from_template
from fl_studio_mcp.utils.universal_project import read_dawproject

TEMPLATE = Path(__file__).parent / "fixtures" / "native_flp_scaffold.flp"

ORIGINAL = (
    '<Clip time="0" duration="4" name="Original">'
    '<Notes id="shared_notes">'
    '<Note time="1" duration="0.5" key="60" vel="0.8" channel="0"/>'
    "</Notes></Clip>"
)


def _source(tmp_path, other_clips, *, first_clip=ORIGINAL, extra=""):
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Project version="1.0"><Application name="Synthetic Linked Notes" version="1"/>'
        '<Transport><Tempo unit="bpm" value="132"/>'
        '<TimeSignature numerator="4" denominator="4"/></Transport>'
        '<Structure><Track id="melody" name="Melody" contentType="notes">'
        '<Channel role="regular" id="channel_1"/></Track></Structure>'
        '<Arrangement><Lanes timeUnit="beats"><Lanes track="melody">'
        '<Clips id="outer_clips">'
        + first_clip
        + other_clips
        + "</Clips></Lanes></Lanes></Arrangement>"
        + extra
        + "</Project>"
    )
    source = tmp_path / "linked.dawproject"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("project.xml", xml)
    return source


def _native(tmp_path, source):
    flpkit = pytest.importorskip("flpkit")
    original_bytes = source.read_bytes()
    template_bytes = TEMPLATE.read_bytes()
    output = tmp_path / "native-linked"
    build_native_flp_from_template(str(source), str(TEMPLATE), str(output))
    assert source.read_bytes() == original_bytes
    assert TEMPLATE.read_bytes() == template_bytes
    receipt = json.loads((output / "native_fidelity_receipt.json").read_text())
    audit = audit_native_flp_bundle(str(output), str(source))
    assert audit["verified"] is True
    assert audit["fl_studio_open_verified"] is False
    return flpkit.read(output / "reconstructed.flp"), receipt


def test_linked_note_timeline_preserves_identity_in_source_graph(tmp_path):
    source = _source(
        tmp_path,
        '<Clip time="8" duration="4" name="Linked" reference="shared_notes"/>',
    )
    graph = read_dawproject(str(source))
    assert len(graph["clips"]) == 2
    original, alias = graph["clips"]
    assert original["reference"] is None
    assert "reference_resolved_as" not in original
    assert alias["reference"] == "shared_notes"
    assert alias["reference_resolved_as"] == "Notes"
    assert alias["notes"] == original["notes"]
    assert alias["start"] == 8
    assert alias["duration"] == 4
    assert not graph["diagnostics"]
    qualified, skipped = qualified_note_clips(graph)
    assert len(qualified) == 2
    assert not skipped
    assert [c["clip_index"] for c in qualified] == [0, 1]


def test_linked_note_clip_writes_distinct_native_pattern_in_same_arrangement(tmp_path):
    source = _source(
        tmp_path,
        '<Clip time="8" duration="4" name="Linked" reference="shared_notes"/>',
    )
    native, receipt = _native(tmp_path, source)
    assert sorted((p.position, p.length, p.track, p.pattern) for p in native.playlist) == [
        (0, 384, 1, 1),
        (768, 384, 1, 2),
    ]
    assert sorted((n.pattern, n.key, n.position, n.length) for n in native.notes) == [
        (1, 60, 96, 48),
        (2, 60, 96, 48),
    ]
    assert receipt["source_notes"] == receipt["exported_notes"] == 2
    assert receipt["source_feature_inventory"]["resolved_note_references"] == 1
    assert receipt["source_feature_inventory"]["unresolved_clip_references"] == 0
    assert receipt["mapped_feature_inventory"]["native_referenced_note_clips"] == 1
    assert receipt["note_status"] == "converted with declared mapping (offline only)"
    assert receipt["mapped_clips"][1]["source_note_indices"] == [0]


def test_linked_note_clip_repeats_supported_playstart_and_loop_windows(tmp_path):
    source = _source(
        tmp_path,
        '<Clip time="8" duration="8" name="Looped Alias" reference="shared_notes" '
        'playStart="1" loopStart="0" loopEnd="4"/>',
    )
    native, receipt = _native(tmp_path, source)
    assert sorted((n.pattern, n.key, n.position) for n in native.notes) == [
        (1, 60, 96),
        (2, 60, 0),
        (2, 60, 384),
    ]
    assert receipt["source_notes"] == 2
    assert receipt["exported_notes"] == 3
    assert receipt["mapped_feature_inventory"]["native_looped_note_clips"] == 1
    assert receipt["mapped_feature_inventory"]["native_offset_note_clips"] == 1
    assert receipt["mapped_feature_inventory"]["native_referenced_note_clips"] == 1
    assert receipt["mapped_clips"][1]["source_note_indices"] == [0, 0]
    assert receipt["note_status"] == "converted with declared mapping (offline only)"


@pytest.mark.parametrize(
    ("target_id", "reason"),
    [
        ("absent_notes", "missing_clip_reference"),
        ("outer_clips", "unsupported_clip_reference_type"),
    ],
)
def test_unknown_or_wrong_timeline_reference_remains_explicit_loss(tmp_path, target_id, reason):
    outer = '<Clip time="8" duration="4" name="Unresolved" reference="' + target_id + '"/>'
    source = _source(tmp_path, outer)
    graph = read_dawproject(str(source))
    assert graph["diagnostics"][0]["kind"] == reason
    assert graph["clips"][1]["notes"] == []
    qualified, skipped = qualified_note_clips(graph)
    assert len(qualified) == 1
    assert skipped[0]["reasons"] == ["clip_reference_not_resolved"]
    assert skipped[0]["source_notes"] == 0


def test_duplicate_timeline_id_does_not_choose_arbitrary_reference(tmp_path):
    source = _source(
        tmp_path,
        '<Clip time="8" duration="4" reference="shared_notes" name="Ambiguous"/>',
        extra='<Scenes><Scene><ClipSlot><Clip time="0" duration="4">'
        '<Notes id="shared_notes"/></Clip></ClipSlot></Scene></Scenes>',
    )
    graph = read_dawproject(str(source))
    assert any(x["kind"] == "ambiguous_clip_reference" for x in graph["diagnostics"])
    assert "reference_resolved_as" not in graph["clips"][1]
    assert qualified_note_clips(graph)[1][0]["reasons"] == ["clip_reference_not_resolved"]


def test_clip_cannot_own_notes_and_reference_another_timeline(tmp_path):
    source = _source(
        tmp_path,
        '<Clip time="8" duration="4" reference="shared_notes" name="Conflicting">'
        '<Notes><Note time="0" duration="1" key="61" vel="0.8"/></Notes></Clip>',
    )
    graph = read_dawproject(str(source))
    assert any(
        item["kind"] == "conflicting_clip_reference_content" for item in graph["diagnostics"]
    )
    assert qualified_note_clips(graph)[1][0]["reasons"] == ["clip_reference_not_resolved"]


def test_reference_target_declaring_seconds_remains_unmapped(tmp_path):
    first = ORIGINAL.replace(
        '<Notes id="shared_notes">', '<Notes id="shared_notes" timeUnit="seconds">'
    )
    source = _source(
        tmp_path,
        '<Clip time="8" duration="4" reference="shared_notes" name="Seconds"/>',
        first_clip=first,
    )
    graph = read_dawproject(str(source))
    assert [c["content_time_unit"] for c in graph["clips"]] == [
        "seconds",
        "seconds",
    ]
    supported, skipped = qualified_note_clips(graph)
    assert supported == []
    assert [entry["reasons"] for entry in skipped] == [
        ["unsupported_time_unit"],
        ["unsupported_time_unit"],
    ]


def test_unresolved_reference_does_not_publish_false_complete_conversion(tmp_path):
    source = _source(
        tmp_path,
        '<Clip time="8" duration="4" reference="unknown_id" name="Unresolved"/>',
    )
    native, receipt = _native(tmp_path, source)
    assert len(native.playlist) == 1
    assert receipt["mapped_feature_inventory"]["native_referenced_note_clips"] == 0
    assert receipt["source_feature_inventory"]["unresolved_clip_references"] == 1
    assert receipt["note_status"] == "approximated / lossy"
    assert receipt["skipped"][0]["reasons"] == ["clip_reference_not_resolved"]


def test_forward_reference_to_notes_timeline_maps_in_document_order(tmp_path):
    later = ORIGINAL.replace('time="0"', 'time="8"', 1)
    source = _source(
        tmp_path,
        later,
        first_clip='<Clip time="0" duration="4" name="Earlier Alias" reference="shared_notes"/>',
    )
    graph = read_dawproject(str(source))
    assert [c["start"] for c in graph["clips"]] == [0, 8]
    assert graph["clips"][0]["reference_resolved_as"] == "Notes"
    assert graph["clips"][0]["notes"] == graph["clips"][1]["notes"]
    mapped, skipped = qualified_note_clips(graph)
    assert len(mapped) == 2
    assert skipped == []


def test_scene_notes_timeline_can_be_linked_into_arrangement(tmp_path):
    scene_content = (
        '<Scenes><Scene><ClipSlot><Clip time="0" duration="4">'
        '<Notes id="scene_notes">'
        '<Note time="0.25" duration="0.5" key="64" vel="0.7"/>'
        "</Notes></Clip></ClipSlot></Scene></Scenes>"
    )
    source = _source(
        tmp_path,
        "",
        first_clip='<Clip time="0" duration="4" name="Scene Linked" reference="scene_notes"/>',
        extra=scene_content,
    )
    graph = read_dawproject(str(source))
    assert len(graph["clips"]) == 1
    assert graph["clips"][0]["reference_resolved_as"] == "Notes"
    native, receipt = _native(tmp_path, source)
    assert len(native.playlist) == 1
    assert [(n.pattern, n.key, n.position) for n in native.notes] == [(1, 64, 24)]
    assert receipt["mapped_feature_inventory"]["native_referenced_note_clips"] == 1


def test_unlinked_v1_bundle_receipt_keeps_previous_inventory_shape(tmp_path):
    source = _source(tmp_path, "")
    _, receipt = _native(tmp_path, source)
    assert "resolved_note_references" not in receipt["source_feature_inventory"]
    assert "unresolved_clip_references" not in receipt["source_feature_inventory"]
    assert "native_referenced_note_clips" not in receipt["mapped_feature_inventory"]


def test_linked_bundle_requires_reference_counts_in_independent_audit(tmp_path):
    source = _source(
        tmp_path,
        '<Clip time="8" duration="4" reference="shared_notes" name="Linked"/>',
    )
    _, receipt = _native(tmp_path, source)
    assert receipt["mapped_feature_inventory"]["native_referenced_note_clips"] == 1
    receipt["mapped_feature_inventory"].pop("native_referenced_note_clips")
    receipt_path = tmp_path / "native-linked" / "native_fidelity_receipt.json"
    receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
    with pytest.raises(ValueError, match="feature inventory"):
        audit_native_flp_bundle(str(tmp_path / "native-linked"), str(source))
