"""Pure protocol contracts: no mock response is evidence of a running FL Studio app.

Real application acceptance requires the actual controller and an observed
product result. These tests only prove that the client REJECTS false positives.
"""

from __future__ import annotations

import ast
import json
import sys
import types
from pathlib import Path

import pytest

from fl_studio_mcp.utils import midi_connection


class RecordingOutputPort:
    def __init__(self):
        self.sent = []
        self.closed = False

    def send(self, message):
        self.sent.append(message)

    def close(self):
        self.closed = True


def _fake_transport(monkeypatch, tmp_path, names):
    monkeypatch.setenv("FL_STUDIO_MCP_SETTINGS_DIR", str(tmp_path))
    monkeypatch.delenv("FL_STUDIO_MCP_MIDI_PORT", raising=False)
    monkeypatch.setattr(midi_connection.platform, "system", lambda: "Windows")
    opened = []

    def open_output(name):
        port = RecordingOutputPort()
        opened.append((name, port))
        return port

    monkeypatch.setitem(
        sys.modules,
        "mido",
        types.SimpleNamespace(
            get_output_names=lambda: list(names),
            open_output=open_output,
            Message=lambda *args, **kwargs: (args, kwargs),
        ),
    )
    return opened


def test_unrelated_midi_outputs_cannot_satisfy_fl_controller_connection(monkeypatch, tmp_path):
    """Real laptop had these two outputs without a running FL Studio controller."""
    opened = _fake_transport(
        monkeypatch,
        tmp_path,
        ["Midinous Clock Port 1", "Microsoft GS Wavetable Synth 0"],
    )
    conn = midi_connection.MIDIConnection()
    assert conn.connect() is False
    assert conn.verify_live() is False
    assert conn.get_status()["connected"] is False
    assert "No unambiguous FL Studio MCP virtual MIDI port" in conn.connection_error
    assert opened == []  # No MIDI trigger sent to arbitrary external instruments.


@pytest.mark.parametrize(
    "reply",
    [
        {"success": True},
        {"success": True, "pong": "f" * 32},
        {"success": False, "error": "controller not responding"},
    ],
)
def test_virtual_port_open_does_not_count_as_fl_controller_proof(monkeypatch, tmp_path, reply):
    opened = _fake_transport(monkeypatch, tmp_path, ["FLStudioMCP virtual cable"])
    conn = midi_connection.MIDIConnection()
    monkeypatch.setattr(conn, "_wait_for_response", lambda timeout: dict(reply))
    assert conn.connect() is False
    assert not conn.is_connected
    assert not conn.get_status()["connected"]
    assert len(opened) == 1
    assert opened[0][1].closed
    command = json.loads(conn._command_file.read_text(encoding="utf-8"))
    assert command["action"] == "mcp.ping"
    assert len(command["params"]["nonce"]) == 32
    assert len(opened[0][1].sent) == 1  # Challenge attempted, not authenticated.


def test_challenge_response_is_a_protocol_contract_not_real_app_acceptance(monkeypatch, tmp_path):
    opened = _fake_transport(monkeypatch, tmp_path, ["FLStudioMCP virtual cable"])
    conn = midi_connection.MIDIConnection()
    nonces = []

    def echo_from_fake(_timeout):
        command = json.loads(conn._command_file.read_text(encoding="utf-8"))
        assert command["action"] == "mcp.ping"
        nonce = command["params"]["nonce"]
        nonces.append(nonce)
        return {"success": True, "pong": nonce}

    monkeypatch.setattr(conn, "_wait_for_response", echo_from_fake)
    assert conn.connect() is True
    assert conn.verify_live() is True
    assert len(nonces) == 2
    assert nonces[0] != nonces[1]
    assert conn.is_connected
    assert len(opened[0][1].sent) == 2
    # A fresh status challenge must invalidate stale connection state.
    monkeypatch.setattr(
        conn,
        "_wait_for_response",
        lambda timeout: {"success": False, "error": "FL Studio controller stopped"},
    )
    assert conn.verify_live() is False
    assert not conn.get_status()["connected"]
    assert opened[0][1].closed
    assert "stopped responding" in conn.connection_error


def test_ambiguous_virtual_ports_require_exact_selection(monkeypatch, tmp_path):
    opened = _fake_transport(monkeypatch, tmp_path, ["loopMIDI 1", "loopMIDI 2"])
    conn = midi_connection.MIDIConnection()
    assert conn.connect() is False
    assert opened == []
    monkeypatch.setenv("FL_STUDIO_MCP_MIDI_PORT", "loopMIDI")
    assert conn.connect() is False
    assert opened == []
    assert "must identify exactly one MIDI port" in conn.connection_error


def test_explicit_port_still_requires_actual_controller_challenge(monkeypatch, tmp_path):
    opened = _fake_transport(monkeypatch, tmp_path, ["User's Virtual Cable"])
    monkeypatch.setenv("FL_STUDIO_MCP_MIDI_PORT", "User's Virtual Cable")
    conn = midi_connection.MIDIConnection()
    monkeypatch.setattr(conn, "_wait_for_response", lambda timeout: {"success": True})
    assert conn.connect() is False
    assert len(opened) == 1
    assert opened[0][1].closed


def test_fl_side_ping_handler_matches_challenge_from_actual_controller_source():
    """Isolate the controller handler branch; not a substitute for executing FL."""
    controller = Path(__file__).resolve().parents[1] / "fl_controller" / "device_FLStudioMCP.py"
    module = ast.parse(controller.read_text(encoding="utf-8"), str(controller))
    dispatch = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "dispatch_command"
    )
    namespace = {}
    exec(compile(ast.Module(body=[dispatch], type_ignores=[]), str(controller), "exec"), namespace)
    nonce = "abcdef0123456789abcdef0123456789"
    assert namespace["dispatch_command"]("mcp.ping", {"nonce": nonce}) == {"pong": nonce}
    for invalid in ({"nonce": nonce[:-1]}, {"nonce": 123}, {"nonce": "z" * 32}, {}):
        assert namespace["dispatch_command"]("mcp.ping", invalid)["error"] == (
            "Invalid MCP controller challenge"
        )
