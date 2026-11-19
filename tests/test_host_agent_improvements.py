"""Tests for host agent improvements: config validation, health check, error types."""
from __future__ import annotations
import json
import tempfile
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.host_agent import (
    load_config, validate_projects_config, ConfigurationError, ProjectError,
    DispatchResult, DispatchOutcome, HostAgentError, ConfigurationError, ProjectError
)
from host.protocol import Frame, encode, decode


class TestConfigLoading(unittest.TestCase):
    """Tests for configuration loading and validation."""
    
    def test_load_default_config(self):
        """Test loading default config when file missing."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = pathlib.Path(tmpdir) / "nonexistent.yaml"
            config = load_config(config_path)
            self.assertEqual(config["projects_root"], "projects")
            self.assertEqual(config["serial"], "auto")
    
    def test_load_valid_config(self):
        """Test loading valid YAML config."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = pathlib.Path(tmpdir) / "config.yaml"
            config_data = {
                "projects_root": "my_projects",
                "editor": "code",
                "serial": "/dev/ttyUSB0"
            }
            config_path.write_text(json.dumps(config_data))
            config = load_config(config_path)
            self.assertEqual(config["projects_root"], "my_projects")
            self.assertEqual(config["editor"], "code")
            self.assertEqual(config["serial"], "/dev/ttyUSB0")
    
    def test_config_missing_required_key(self):
        """Test that missing required key raises ConfigurationError."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = pathlib.Path(tmpdir) / "config.yaml"
            config_path.write_text("editor: code\n")  # missing projects_root and serial
            with self.assertRaises(ConfigurationError) as cm:
                load_config(config_path)
            # Either missing key could be reported first
            self.assertTrue(
                "projects_root" in str(cm.exception) or "serial" in str(cm.exception)
            )
    
    def test_config_path_escape(self):
        """Test that projects_root escaping root raises ConfigurationError."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = pathlib.Path(tmpdir) / "config.yaml"
            config_data = {"projects_root": "../outside", "serial": "auto"}
            config_path.write_text(json.dumps(config_data))
            with self.assertRaises(ConfigurationError) as cm:
                load_config(pathlib.Path(tmpdir) / "config.yaml")
            self.assertIn("escapes", str(cm.exception).lower())
    
    def test_load_default_config(self):
        """Test loading default config when file missing."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = pathlib.Path(tmpdir) / "nonexistent.yaml"
            config = load_config(config_path)
            self.assertEqual(config["projects_root"], "projects")
            self.assertEqual(config["serial"], "auto")
    
    def test_load_valid_config(self):
        """Test loading valid YAML config."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_path = pathlib.Path(tmpdir) / "config.yaml"
            config_data = {
                "projects_root": "my_projects",
                "editor": "code",
                "serial": "/dev/ttyUSB0"
            }
            config_path.write_text(json.dumps(config_data))
            config = load_config(config_path)
            self.assertEqual(config["projects_root"], "my_projects")
            self.assertEqual(config["editor"], "code")
            self.assertEqual(config["serial"], "/dev/ttyUSB0")


class TestProjectValidation(unittest.TestCase):
    """Tests for project validation."""
    
    def test_validate_projects_config_warnings(self):
        """Test that validation logs warnings for missing projects."""
        # This test just ensures it doesn't crash
        config = {"projects_root": "projects"}
        validate_projects_config(config)  # Should not raise


class TestErrorTypes(unittest.TestCase):
    """Tests for new error types."""
    
    def test_host_agent_error_hierarchy(self):
        """Test error hierarchy."""
        self.assertTrue(issubclass(ConfigurationError, HostAgentError))
        self.assertTrue(issubclass(ProjectError, HostAgentError))
        self.assertTrue(issubclass(HostAgentError, Exception))
    
    def test_project_error_message(self):
        """Test ProjectError message formatting."""
        exc = ProjectError("test message")
        self.assertEqual(str(exc), "test message")


class TestProtocolWithNewErrors(unittest.TestCase):
    """Tests that protocol still works with new error handling."""
    
    def test_ping_frame(self):
        """Test PING frame encoding/decoding."""
        frame = Frame(1, "PING", {})
        encoded = encode(frame)
        decoded = decode(encoded)
        self.assertEqual(decoded.seq, 1)
        self.assertEqual(decoded.verb, "PING")
        self.assertEqual(decoded.fields, {})
    
    def test_run_simulation_frame(self):
        """Test RUN_SIMULATION frame."""
        frame = Frame(2, "RUN_SIMULATION", {"project": "amplifier", "open": "1"})
        encoded = encode(frame)
        decoded = decode(encoded)
        self.assertEqual(decoded.seq, 2)
        self.assertEqual(decoded.verb, "RUN_SIMULATION")
        self.assertEqual(decoded.fields["project"], "amplifier")
        self.assertEqual(decoded.fields["open"], "1")
    
    def test_crc_error_detection(self):
        """Test CRC error detection."""
        # Corrupt a valid frame
        frame = Frame(1, "PING", {})
        encoded = encode(frame)
        # Corrupt last byte before newline
        corrupted = encoded[:-2] + b"00" + encoded[-1:]
        with self.assertRaises(ValueError) as cm:
            decode(corrupted)
        self.assertIn("CRC mismatch", str(cm.exception))
    
    def test_oversize_frame_rejected_at_encode(self):
        """Test oversize frame rejected at encode time."""
        large_fields = {"key": "x" * 200}
        frame = Frame(1, "PING", large_fields)
        with self.assertRaises(ValueError) as cm:
            encode(frame)
        self.assertIn("frame exceeds 128 bytes", str(cm.exception))
    
    def test_oversize_frame_rejected_at_decode(self):
        """Test oversize frame rejected at decode time."""
        # Manually create an oversize frame
        oversize_frame = b"@" + b"x" * 130 + b"\n"
        with self.assertRaises(ValueError) as cm:
            decode(oversize_frame)
        # Should be rejected for size or CRC
        self.assertTrue("frame" in str(cm.exception).lower() or "crc" in str(cm.exception).lower())


class TestErrorTypes(unittest.TestCase):
    """Tests for new error types."""
    
    def test_host_agent_error_hierarchy(self):
        """Test error hierarchy."""
        self.assertTrue(issubclass(ConfigurationError, HostAgentError))
        self.assertTrue(issubclass(ProjectError, HostAgentError))
        self.assertTrue(issubclass(HostAgentError, Exception))
    
    def test_project_error_message(self):
        """Test ProjectError message formatting."""
        exc = ProjectError("test message")
        self.assertEqual(str(exc), "test message")


class TestDispatchResult(unittest.TestCase):
    """Tests for dispatch result types."""
    
    def test_dispatch_result_enum(self):
        """Test DispatchResult enum values."""
        self.assertEqual(DispatchResult.SUCCESS.value, "success")
        self.assertEqual(DispatchResult.ERROR.value, "error")
        self.assertEqual(DispatchResult.RETRY.value, "retry")


if __name__ == "__main__":
    unittest.main()
