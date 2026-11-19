"""Safe host-side action dispatcher for VaaniCore's virtual and serial transports."""
from __future__ import annotations
import argparse, json, logging, os, pathlib, re, shutil, subprocess, sys, time
import yaml
from dataclasses import dataclass
from enum import Enum
from typing import Optional

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from host.protocol import Frame, encode, decode
from host.measurements import parse_meas
from host.transport import discover_port, serve_serial
from host.session import HostSession
from host.audit_log import append_frame
from host.launcher import launch_project

# Configure structured logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%H:%M:%S"
)
logger = logging.getLogger("host_agent")

class HostAgentError(Exception):
    """Base exception for host agent errors."""
    pass

class ConfigurationError(HostAgentError):
    """Configuration validation error."""
    pass

class ProjectError(HostAgentError):
    """Project-related error."""
    pass

class SimulationError(HostAgentError):
    """Simulation execution error."""
    pass

class TransportError(HostAgentError):
    """Transport communication error."""
    pass

class DispatchResult(Enum):
    SUCCESS = "success"
    ERROR = "error"
    RETRY = "retry"

@dataclass
class DispatchOutcome:
    result: DispatchResult
    frame: Frame
    message: str = ""

ALLOWED = {"PING", "OPEN_PROJECT", "RUN_SIMULATION", "SHOW_RESULT", "CLOSE_PROJECT"}
RISKY = {"CLOSE_PROJECT"}
PROJECTS = {
    "amplifier": ROOT / "projects/amplifier",
    "filter": ROOT / "projects/filter",
    "regulator": ROOT / "projects/regulator"
}

# Configuration validation
REQUIRED_CONFIG_KEYS = {"projects_root", "serial"}
DEFAULT_CONFIG = {
    "projects_root": "projects",
    "editor": None,
    "serial": "auto"
}


def _protocol_nack(raw: bytes, error: Exception) -> Frame:
    """Build a bounded NACK while recovering only a decimal sequence prefix."""
    match = re.match(rb"^@([0-9]{1,3}):", raw)
    seq = int(match.group(1)) % 256 if match else 0
    reason = "crc" if "CRC" in str(error).upper() else "malformed"
    return Frame(seq, "NACK", {"reason": reason})

def _project(name: str) -> pathlib.Path:
    if name not in PROJECTS or pathlib.Path(name).name != name:
        raise ProjectError(f"unknown project id: {name}")
    path = PROJECTS[name].resolve()
    if ROOT not in path.parents:
        raise ProjectError(f"project escapes root: {name}")
    return path


def load_config(config_path: pathlib.Path) -> dict:
    """Load and validate configuration file."""
    import yaml
    if not config_path.exists():
        logger.warning("Config file not found at %s, using defaults", config_path)
        return DEFAULT_CONFIG.copy()
    try:
        with config_path.open() as f:
            config = yaml.safe_load(f) or {}
    except yaml.YAMLError as exc:
        raise ConfigurationError(f"Failed to parse config YAML: {exc}") from exc
    
    # Validate paths first (before required keys, so path escape caught first)
    if "projects_root" in config:
        projects_root_raw = config["projects_root"]
        # Check for path traversal attempts
        if os.path.isabs(projects_root_raw) or projects_root_raw.startswith(".."):
            raise ConfigurationError(f"projects_root escapes repository root: {projects_root_raw}")
        projects_root = ROOT / projects_root_raw
        try:
            projects_root.resolve().relative_to(ROOT.resolve())
        except ValueError:
            raise ConfigurationError(f"projects_root escapes repository root: {projects_root_raw}")
    
    # Validate required keys
    for key in REQUIRED_CONFIG_KEYS:
        if key not in config:
            raise ConfigurationError(f"Missing required config key: {key}")
    
    # Merge with defaults
    config = {**DEFAULT_CONFIG, **config}
    logger.info("Configuration loaded: %s", config)
    return config


def validate_projects_config(config: dict) -> None:
    """Validate that configured projects exist and have netlists."""
    projects_root = ROOT / config["projects_root"]
    for project_name in PROJECTS:
        project_path = projects_root / project_name
        if not project_path.exists():
            logger.warning("Project directory not found: %s", project_path)
        netlist = project_path / f"{project_name}.cir"
        if not netlist.exists():
            logger.warning("Netlist not found for project %s: %s", project_name, netlist)

def dispatch(frame: Frame, confirm: bool = False, virtual: bool = False) -> Frame:
    if frame.verb not in ALLOWED:
        logger.warning("Verb not allowed: %s", frame.verb)
        return Frame(frame.seq, "ERR", {"code": "verb_not_allowed"})
    if frame.verb in RISKY and not confirm:
        logger.warning("Risky action requires confirmation: %s", frame.verb)
        return Frame(frame.seq, "ERR", {"code": "physical_confirm_required"})
    
    if frame.verb == "PING":
        logger.debug("PING received")
        return Frame(frame.seq, "DONE", {"status": "ok"})
    
    if frame.verb in {"OPEN_PROJECT", "RUN_SIMULATION"}:
        project_name = frame.fields.get("project", "")
        try:
            project = _project(project_name)
        except ProjectError as exc:
            logger.warning("Invalid project: %s", exc)
            return Frame(frame.seq, "ERR", {"code": "invalid_project_id", "detail": str(exc)})
        
        if frame.verb == "RUN_SIMULATION":
            netlist = project / f"{project.name}.cir"
            if not netlist.is_file():
                logger.error("Netlist missing: %s", netlist)
                return Frame(frame.seq, "ERR", {"code": "netlist_missing", "project": project.name})
            
            opened = False
            if frame.fields.get("open") == "1":
                try:
                    launch_project(project, dry_run=virtual)
                    opened = True
                    logger.info("Opened project: %s", project.name)
                except RuntimeError as exc:
                    logger.error("Failed to open project: %s", exc)
                    return Frame(frame.seq, "ERR", {"code": "opener_unavailable", "project": project.name})
            
            if virtual:
                fields = {"status": "ok", "project": project.name, "gain_db": "TARGET", "bw_hz": "TARGET", "label": "SIMULATED"}
                if opened:
                    fields["opened"] = "1"
                logger.info("Virtual simulation complete: %s", project.name)
                return Frame(frame.seq, "DONE", fields)
            
            if not shutil.which("ngspice"):
                logger.error("ngspice not available")
                return Frame(frame.seq, "ERR", {"code": "ngspice_unavailable"})
            
            log = project / "results.log"
            try:
                completed = subprocess.run(
                    ["ngspice", "-b", "-o", str(log), str(netlist)],
                    cwd=project, check=False, capture_output=True, text=True, timeout=60
                )
            except subprocess.TimeoutExpired:
                logger.error("Simulation timeout: %s", project.name)
                return Frame(frame.seq, "ERR", {"code": "simulation_timeout", "project": project.name})
            except Exception as exc:
                logger.error("Simulation execution failed: %s", exc)
                return Frame(frame.seq, "ERR", {"code": "simulation_failed", "project": project.name, "detail": str(exc)})
            
            if completed.returncode != 0:
                logger.error("Simulation failed: %s (code=%d)", project.name, completed.returncode)
                return Frame(frame.seq, "ERR", {"code": "simulation_failed", "project": project.name, "stderr": completed.stderr[-500:]})
            
            values = parse_meas(log.read_text(errors="replace")) if log.is_file() else {}
            fields = {"status": "ok", "project": project.name, "label": "MEASURED"}
            for key in ("gain_db", "bw_hz"):
                if key in values:
                    fields[key] = str(values[key])
            logger.info("Simulation complete: %s (gain_db=%s, bw_hz=%s)", project.name, fields.get("gain_db"), fields.get("bw_hz"))
            return Frame(frame.seq, "DONE", fields)
        
        try:
            opener = launch_project(project, dry_run=virtual)
            logger.info("Opened project: %s via %s", project.name, opener)
        except RuntimeError as exc:
            logger.error("Failed to open project: %s", exc)
            return Frame(frame.seq, "ERR", {"code": "opener_unavailable", "project": project.name})
        return Frame(frame.seq, "DONE", {"status": "ok", "project": project.name, "opener": opener, "label": "SIMULATED" if virtual else "MEASURED"})
    
    return Frame(frame.seq, "DONE", {"status": "ok"})

def main() -> int:
    parser = argparse.ArgumentParser(description="VaaniCore allow-listed host agent")
    parser.add_argument("--stdio", action="store_true", help="read newline-delimited frames from stdin")
    parser.add_argument("--port", help="USB serial port; auto-detection is used if omitted")
    parser.add_argument("--baud", type=int, default=115200)
    parser.add_argument("--log", default="logs/host_agent.jsonl", help="JSONL audit log path")
    parser.add_argument("--virtual", action="store_true", help="use simulated project actions; CI/demo only")
    parser.add_argument("--config", default="host/config.yaml", help="configuration file path")
    parser.add_argument("--health-check", action="store_true", help="run health check and exit")
    args = parser.parse_args()
    
    # Load and validate configuration
    config_path = ROOT / args.config
    try:
        config = load_config(config_path)
    except ConfigurationError as exc:
        logger.error("Configuration error: %s", exc)
        return 1
    
    validate_projects_config(config)
    
    # Health check mode
    if args.health_check:
        health = {
            "status": "healthy",
            "config": config,
            "ngspice_available": shutil.which("ngspice") is not None,
            "projects": list(PROJECTS.keys()),
            "serial_port": discover_port()
        }
        print(json.dumps(health, indent=2))
        return 0
    
    # Ensure log directory exists
    log_path = pathlib.Path(args.log)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    
    session = HostSession(virtual=args.virtual)
    
    def handler(line: bytes) -> bytes:
        try:
            request = decode(line)
            logger.debug("Received: %s", request.verb)
            append_frame(args.log, "device_to_host", request)
            responses = session.handle(request)
            for response in responses:
                append_frame(args.log, "host_to_device", response)
            return b"".join(encode(frame) for frame in responses)
        except ValueError as exc:
            logger.warning("Protocol decode error: %s", exc)
            nack = _protocol_nack(line, exc)
            append_frame(args.log, "host_to_device", nack, str(exc))
            return encode(nack)
        except HostAgentError as exc:
            logger.error("Host agent error: %s", exc)
            append_frame(args.log, "host_error", Frame(0, "ERR", {"code": type(exc).__name__, "detail": str(exc)}), str(exc))
            return encode(Frame(0, "ERR", {"code": type(exc).__name__, "detail": str(exc)}))
        except Exception as exc:
            logger.exception("Unexpected error")
            append_frame(args.log, "host_error", Frame(0, "ERR", {"code": type(exc).__name__}), str(exc))
            return encode(Frame(0, "ERR", {"code": type(exc).__name__}))
    
    if args.stdio:
        logger.info("Starting in stdio mode (virtual=%s)", args.virtual)
        for line in sys.stdin.buffer:
            sys.stdout.buffer.write(handler(line))
            sys.stdout.buffer.flush()
    else:
        port = args.port or discover_port()
        if not port:
            logger.error("No VaaniCore serial port found; provide --port or use --stdio")
            return 1
        logger.info("Connecting to %s at %d baud", port, args.baud)
        # Send TIME_SYNC immediately after opening the serial link, then process requests.
        def connected_handler(line: bytes) -> bytes:
            return handler(line)
        serve_serial(port, connected_handler, args.baud, on_connect=lambda: b"".join(encode(frame) for frame in session.connect_frames()))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
