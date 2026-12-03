"""MIDI-based connection to FL Studio.

This module provides communication with FL Studio via MIDI messages and JSON files.
The approach is:
1. Write command data to a JSON file
2. Send a MIDI trigger note to FL Studio
3. FL Studio's MIDI controller script executes the command
4. Read the response from a JSON file

This is similar to how the piano_roll module works, but uses MIDI for triggering
instead of keystrokes.
"""

from __future__ import annotations

import json
import os
import platform
import secrets
import threading
import time
from pathlib import Path
from typing import Any

# The JSON command/response filenames are shared even across MIDIConnection
# instances. One process-wide lock avoids cross-instance request collisions.
_COMMAND_TRANSACTION_LOCK = threading.RLock()


def get_fl_settings_base() -> Path:
    """Get the FL Studio Settings directory (shared base for Hardware/Piano roll)."""
    system = platform.system()

    env_dir = os.environ.get("FL_STUDIO_MCP_SETTINGS_DIR")
    if env_dir:
        return Path(env_dir).expanduser()

    # Upstream PR #3: user-data roots (Image-Line folder) are distinct from
    # the full Settings path supplied by FL_STUDIO_MCP_SETTINGS_DIR above.
    user_data_dir = os.environ.get("FL_STUDIO_USER_DATA_DIR")
    if user_data_dir:
        return Path(user_data_dir).expanduser() / "FL Studio" / "Settings"

    if system == "Windows":
        import winreg

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                documents = Path(os.path.expandvars(winreg.QueryValueEx(key, "Personal")[0]))
        except (OSError, ValueError):
            documents = Path.home() / "Documents"
        base = documents / "Image-Line" / "FL Studio" / "Settings"
        onedrive = Path.home() / "OneDrive" / "Documents" / "Image-Line" / "FL Studio" / "Settings"
        if (onedrive / "Hardware" / "FLStudioMCP" / "device_FLStudioMCP.py").is_file():
            return onedrive
        return base

    if system == "Darwin":
        return Path.home() / "Documents" / "Image-Line" / "FL Studio" / "Settings"

    # Linux: resolve the settings dir used by FL Studio running under Wine.
    # ~/.wine/drive_c/users/<user>/Documents is typically a symlink to the XDG
    # documents folder (here: ~/Dokumente); FL writes its user data below it.
    candidates = []
    wine_users = Path.home() / ".wine" / "drive_c" / "users"
    if wine_users.is_dir():
        for user_dir in sorted(wine_users.iterdir()):
            docs = user_dir / "Documents"
            if docs.exists():
                candidates.append(docs / "Image-Line" / "FL Studio" / "Settings")
    candidates.append(Path.home() / "Documents" / "Image-Line" / "FL Studio" / "Settings")
    candidates.append(Path.home() / "Dokumente" / "Image-Line" / "FL Studio" / "Settings")

    for cand in candidates:
        if cand.is_dir():
            return cand

    # Nothing found yet (FL never ran): use the first candidate so files land
    # in a stable, documented location.
    return candidates[0]


def _get_fl_hardware_dir() -> Path:
    """Get the FL Studio Hardware scripts directory."""
    base = get_fl_settings_base()
    hardware_dir = base / "Hardware" / "FLStudioMCP"
    hardware_dir.mkdir(parents=True, exist_ok=True)
    return hardware_dir


class MIDIConnection:
    """MIDI-based connection to FL Studio.

    Communicates with FL Studio via:
    - JSON files for command/response data
    - MIDI trigger note to execute commands
    """

    # MIDI trigger note (same as in FL Studio controller script)
    TRIGGER_NOTE = 127

    def __init__(self) -> None:
        # All requests share one command/response JSON pair and a MIDI port.
        self._command_lock = _COMMAND_TRANSACTION_LOCK
        self._port = None
        self._port_name: str | None = None
        self._connected = False
        self._error: str | None = None

        # File paths for JSON communication
        self._hardware_dir = _get_fl_hardware_dir()
        self._command_file = self._hardware_dir / "mcp_command.json"
        self._response_file = self._hardware_dir / "mcp_response.json"

    @property
    def is_connected(self) -> bool:
        """Check if connected to FL Studio."""
        return self._connected and self._port is not None

    @property
    def connection_error(self) -> str | None:
        """Get the last connection error, if any."""
        return self._error

    def connect(self) -> bool:
        """Attempt to connect to FL Studio via MIDI.

        Returns True if connection successful, False otherwise.
        """
        if self._connected and self._port is not None:
            return True

        try:
            import mido
        except ImportError:
            self._error = "mido library not installed. Install with: pip install mido python-rtmidi"
            return False

        # Find available MIDI output ports
        try:
            output_ports = mido.get_output_names()
        except Exception as e:
            self._error = f"Failed to get MIDI ports: {e}"
            return False

        if not output_ports:
            self._error = (
                "No MIDI output ports found. On Mac, enable IAC Driver in Audio MIDI Setup."
            )
            return False

        system = platform.system()

        env_port = os.environ.get("FL_STUDIO_MCP_MIDI_PORT")
        if env_port:
            exact = [p for p in output_ports if p == env_port]
            matches = exact or [p for p in output_ports if env_port in p]
            if len(matches) != 1:
                self._error = (
                    f"FL_STUDIO_MCP_MIDI_PORT ({env_port!r}) must identify exactly "
                    f"one MIDI port; matched {matches!r}. Available: {output_ports!r}"
                )
                return False
            target_port = matches[0]
        elif system == "Linux":
            # FL Studio under Wine: the persistent kernel "Midi Through" ALSA
            # port is the reliable Linux->Wine bridge (verified with a
            # winegcc midiIn test). Never fall back to the first port blindly
            # -- that would send trigger notes to real hardware.
            target_port = next((p for p in output_ports if "Midi Through" in p), None)
            if target_port is None:
                self._error = (
                    "No 'Midi Through' ALSA port found (snd-seq-dummy). "
                    "Enable it or set FL_STUDIO_MCP_MIDI_PORT. Ports: "
                    f"{output_ports}"
                )
                return False
        else:
            # Never send controller triggers to an arbitrary MIDI instrument.
            # Named virtual ports are candidates only; the FL Studio script
            # must still echo a fresh challenge before we report connected.
            candidates = [
                p
                for p in output_ports
                if "flstudiomcp" in p.lower()
                or (system == "Windows" and "loopmidi" in p.lower())
                or (system == "Darwin" and "iac driver" in p.lower())
            ]
            if len(candidates) != 1:
                self._error = (
                    "No unambiguous FL Studio MCP virtual MIDI port. "
                    "Create one (such as FLStudioMCP in loopMIDI), or set "
                    "FL_STUDIO_MCP_MIDI_PORT to its unique name. "
                    f"Candidates: {candidates!r}; available: {output_ports!r}"
                )
                return False
            target_port = candidates[0]

        with self._command_lock:
            try:
                self._port = mido.open_output(target_port)
                self._port_name = target_port
                # An opened MIDI port is NOT a responding FL Studio instance.
                self._connected = False
                verified, reason = self._challenge_locked()
                if not verified:
                    self._disconnect_locked()
                    self._error = f"FL Studio controller not verified on {target_port!r}: {reason}"
                    return False
                self._connected = True
                self._error = None
                return True
            except Exception as exc:
                self._disconnect_locked()
                self._error = f"FL Studio MIDI connection failed on {target_port!r}: {exc}"
                return False

    def disconnect(self) -> None:
        """Close the MIDI port without racing an in-flight transaction."""
        with self._command_lock:
            self._disconnect_locked()

    def _disconnect_locked(self) -> None:
        if self._port is not None:
            try:
                self._port.close()
            except Exception:
                pass
            self._port = None
        self._connected = False
        self._port_name = None

    def _challenge_locked(self) -> tuple[bool, str]:
        """Require FL-side controller proof, not a MIDI-port-open status flag."""
        nonce = secrets.token_hex(16)
        reply = self._send_command_locked(
            "mcp.ping", {"nonce": nonce}, timeout=2.0, require_connected=False
        )
        if reply.get("success") is True and reply.get("pong") == nonce:
            return True, ""
        return False, str(reply.get("error") or "missing matching MCP challenge response")

    def verify_live(self) -> bool:
        """Probe the actual FL controller on every explicit connection-status query."""
        with self._command_lock:
            if not self.is_connected:
                return self.connect()
            verified, reason = self._challenge_locked()
            if not verified:
                port = self._port_name
                self._disconnect_locked()
                self._error = f"FL Studio controller stopped responding on {port!r}: {reason}"
                return False
            self._error = None
            return True

    def ensure_connected(self) -> None:
        """Require an FL Studio controller response before permitting commands."""
        if not self.is_connected and not self.connect():
            raise RuntimeError(self._error or "Failed to verify FL Studio controller")

    def send_command(
        self,
        action: str,
        params: dict[str, Any] | None = None,
        timeout: float = 2.0,
    ) -> dict[str, Any]:
        """Send a command to FL Studio and wait for response.

        Args:
            action: The command action (e.g., "transport.start", "mixer.setTrackVolume")
            params: Optional parameters for the command
            timeout: Maximum time to wait for response in seconds

        Returns:
            Response dictionary from FL Studio

        Raises:
            RuntimeError: If not connected or command fails
        """
        with self._command_lock:
            return self._send_command_locked(action, params, timeout)

    def _send_command_locked(
        self,
        action: str,
        params: dict[str, Any] | None,
        timeout: float,
        *,
        require_connected: bool = True,
    ) -> dict[str, Any]:
        """Perform one transaction; handshake avoids recursively reconnecting."""
        if require_connected:
            self.ensure_connected()

        # Prepare command
        command = {
            "action": action,
            "params": params or {},
        }

        # Write command to file
        try:
            self._command_file.write_text(json.dumps(command, indent=2))
        except Exception as e:
            return {"success": False, "error": f"Failed to write command file: {e}"}

        # Clear old response file
        if self._response_file.exists():
            try:
                self._response_file.unlink()
            except Exception:
                pass

        # Send MIDI trigger
        try:
            import mido

            trigger_msg = mido.Message("note_on", note=self.TRIGGER_NOTE, velocity=127)
            self._port.send(trigger_msg)
        except Exception as e:
            return {"success": False, "error": f"Failed to send MIDI trigger: {e}"}

        # Wait for response
        return self._wait_for_response(timeout)

    def _wait_for_response(self, timeout: float) -> dict[str, Any]:
        """Wait for response file to appear and read it.

        Args:
            timeout: Maximum time to wait in seconds

        Returns:
            Response dictionary or error dict if timeout
        """
        start_time = time.time()
        poll_interval = 0.02  # 20ms between checks

        last_error: str | None = None
        while time.time() - start_time < timeout:
            if self._response_file.exists():
                try:
                    response_text = self._response_file.read_text(encoding="utf-8")
                    response = json.loads(response_text)
                    if not isinstance(response, dict):
                        raise ValueError(f"unexpected JSON type {type(response).__name__}")
                except (ValueError, OSError) as e:  # ValueError covers JSON/Unicode decode errors
                    # The controller is most likely still writing the file
                    # (FL's interpreter cannot rename atomically); poll again
                    # instead of failing on a half-written response.
                    last_error = f"{type(e).__name__}: {e}"
                    time.sleep(poll_interval)
                    continue

                # Clean up response file
                try:
                    self._response_file.unlink()
                except Exception:
                    pass

                return response

            time.sleep(poll_interval)

        if last_error:
            return {
                "success": False,
                "error": f"Response file never became readable within {timeout}s ({last_error})",
            }

        return {
            "success": False,
            "error": (
                f"Timeout waiting for FL Studio response after {timeout}s. "
                "Make sure FL Studio is running and the MCP controller is enabled "
                "in MIDI Settings."
            ),
        }

    def get_status(self) -> dict[str, Any]:
        """Get connection status information."""
        try:
            import mido

            output_ports = mido.get_output_names()
        except Exception:
            output_ports = []

        return {
            "connected": self.is_connected,
            "port_name": self._port_name,
            "available_ports": output_ports,
            "command_file": str(self._command_file),
            "response_file": str(self._response_file),
            "error": self._error,
        }


# Global connection instance
_connection: MIDIConnection | None = None


def get_connection() -> MIDIConnection:
    """Get the global MIDI connection instance."""
    global _connection
    with _COMMAND_TRANSACTION_LOCK:
        if _connection is None:
            _connection = MIDIConnection()
        return _connection


def reset_connection() -> None:
    """Reset the connection state to allow reconnection attempts."""
    global _connection
    with _COMMAND_TRANSACTION_LOCK:
        if _connection is not None:
            _connection.disconnect()
            _connection = None
