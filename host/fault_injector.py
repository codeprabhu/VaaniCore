"""Fault injection and security testing utilities for VaaniCore."""
from __future__ import annotations
import random
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Callable
from contextlib import contextmanager

logger = logging.getLogger(__name__)


class FaultType(Enum):
    """Types of faults that can be injected."""
    CRC_CORRUPTION = "crc_corruption"
    FRAME_DROP = "frame_drop"
    FRAME_DELAY = "frame_delay"
    FRAME_REORDER = "frame_reorder"
    BIT_FLIP = "bit_flip"
    BUFFER_OVERFLOW = "buffer_overflow"
    TIMEOUT = "timeout"
    USB_DISCONNECT = "usb_disconnect"
    VOLTAGE_DROOP = "voltage_droop"
    EMI_BURST = "emi_burst"


class FaultSeverity(Enum):
    """Severity of injected fault."""
    TRANSIENT = "transient"      # Single occurrence
    INTERMITTENT = "intermittent"  # Recurring with pattern
    PERMANENT = "permanent"      # Persistent until cleared


@dataclass
class FaultConfig:
    """Configuration for a fault injection."""
    fault_type: FaultType
    severity: FaultSeverity = FaultSeverity.TRANSIENT
    probability: float = 0.1      # Probability of injection (0.0-1.0)
    parameters: dict = field(default_factory=dict)  # Fault-specific parameters


class FaultInjector:
    """Injects faults into the communication channel for testing."""
    
    def __init__(self, seed: int = None):
        self.rng = random.Random(seed)
        self.active_faults: dict[FaultType, FaultConfig] = {}
        self.fault_callbacks: dict[FaultType, list[Callable]] = {}
        self.stats = {ft: {"injected": 0, "recovered": 0} for ft in FaultType}
    
    def add_fault(self, config: FaultConfig) -> None:
        """Add a fault configuration."""
        self.active_faults[config.fault_type] = config
        logger.info("Added fault: %s (severity=%s, prob=%.2f)", 
                   config.fault_type.value, config.severity.value, config.probability)
    
    def remove_fault(self, fault_type: FaultType) -> bool:
        """Remove a fault configuration."""
        if fault_type in self.active_faults:
            del self.active_faults[fault_type]
            logger.info("Removed fault: %s", fault_type.value)
            return True
        return False
    
    def clear_all(self) -> None:
        """Clear all active faults."""
        self.active_faults.clear()
        logger.info("Cleared all faults")
    
    def should_inject(self, fault_type: FaultType) -> bool:
        """Determine if a fault should be injected."""
        if fault_type not in self.active_faults:
            return False
        config = self.active_faults[fault_type]
        return self.rng.random() < config.probability
    
    def inject_crc_corruption(self, frame_bytes: bytes) -> bytes:
        """Inject CRC corruption into a frame."""
        if not self.should_inject(FaultType.CRC_CORRUPTION):
            return frame_bytes
        
        # Corrupt the last 4 bytes (CRC) before newline
        if len(frame_bytes) >= 5 and frame_bytes.endswith(b'\n'):
            corrupted = bytearray(frame_bytes)
            # Flip 1-3 bits in the CRC
            crc_start = len(corrupted) - 5  # 4 CRC chars + newline
            for i in range(crc_start, crc_start + 4):
                if i < len(corrupted):
                    bit = 1 << self.rng.randint(0, 7)
                    corrupted[i] ^= bit
            self.stats[FaultType.CRC_CORRUPTION]["injected"] += 1
            logger.debug("Injected CRC corruption")
            return bytes(corrupted)
        return frame_bytes
    
    def inject_bit_flip(self, data: bytes, max_flips: int = 3) -> bytes:
        """Inject random bit flips."""
        if not self.should_inject(FaultType.BIT_FLIP):
            return data
        
        corrupted = bytearray(data)
        num_flips = self.rng.randint(1, max_flips)
        for _ in range(num_flips):
            idx = self.rng.randint(0, len(corrupted) - 1)
            bit = 1 << self.rng.randint(0, 7)
            corrupted[idx] ^= bit
        
        self.stats[FaultType.BIT_FLIP]["injected"] += 1
        logger.debug("Injected %d bit flips", num_flips)
        return bytes(corrupted)
    
    def should_drop_frame(self) -> bool:
        """Determine if a frame should be dropped."""
        return self.should_inject(FaultType.FRAME_DROP)
    
    def inject_delay(self, base_delay: float) -> float:
        """Add random delay."""
        if not self.should_inject(FaultType.FRAME_DELAY):
            return base_delay
        
        # Add 10-500ms random delay
        extra = random.uniform(0.01, 0.5)
        logger.debug("Injected delay: %.3fs", extra)
        return base_delay + extra
    
    def should_disconnect_usb(self) -> bool:
        """Simulate USB disconnect."""
        return self.should_inject(FaultType.USB_DISCONNECT)
    
    def inject_voltage_droop(self, voltage: float) -> float:
        """Simulate voltage droop (10-20% drop)."""
        if not self.should_inject(FaultType.VOLTAGE_DROOP):
            return voltage
        droop = random.uniform(0.1, 0.2)
        logger.warning("Voltage droop injected: %.1f%%", droop * 100)
        return voltage * (1 - droop)
    
    def get_stats(self) -> dict:
        """Get injection statistics."""
        return {ft.value: stats for ft, stats in self.stats.items()}


class SecurityAuditor:
    """Security auditing and hardening checks."""
    
    @staticmethod
    def check_firmware_signature(firmware_path: str) -> bool:
        """Verify firmware signature (placeholder)."""
        # In production: verify ED25519 signature
        logger.info("Firmware signature verification: NOT IMPLEMENTED")
        return False
    
    @staticmethod
    def check_nvs_encryption() -> bool:
        """Verify NVS encryption is enabled."""
        # In production: check ESP32 flash encryption + NVS encryption
        logger.info("NVS encryption check: NOT IMPLEMENTED")
        return False
    
    @staticmethod
    def check_rate_limiting() -> bool:
        """Check rate limiting is configured."""
        # In production: verify rate limits on all interfaces
        logger.info("Rate limiting check: NOT IMPLEMENTED")
        return False
    
    @staticmethod
    def check_sandbox_execution() -> bool:
        """Verify tool execution is sandboxed."""
        # In production: verify seccomp profiles, namespace isolation
        logger.info("Sandbox execution check: NOT IMPLEMENTED")
        return False
    
    @staticmethod
    def check_audit_log_integrity() -> bool:
        """Verify audit log integrity (hash chain)."""
        # In production: verify hash chain integrity
        logger.info("Audit log integrity check: NOT IMPLEMENTED")
        return False
    
    @classmethod
    def run_security_audit(cls) -> dict:
        """Run all security checks."""
        results = {
            "firmware_signature": cls.check_firmware_signature(""),
            "nvs_encryption": cls.check_nvs_encryption(),
            "rate_limiting": cls.check_rate_limiting(),
            "sandbox_execution": cls.check_sandbox_execution(),
            "audit_log_integrity": cls.check_audit_log_integrity(),
        }
        passed = sum(1 for v in results.values() if v)
        total = len(results)
        logger.info("Security audit: %d/%d passed", passed, total)
        return {"results": results, "passed": passed, "total": total}


class FaultInjectionHarness:
    """Test harness for running fault injection scenarios."""
    
    def __init__(self, fault_injector: FaultInjector = None):
        self.injector = fault_injector or FaultInjector()
        self.results: list[dict] = []
    
    def add_scenario(self, name: str, fault_config: FaultConfig, 
                     test_fn: callable, expected_behavior: str):
        """Register a fault injection scenario."""
        self.results.append({
            "name": name,
            "config": fault_config,
            "test_fn": test_fn,
            "expected": expected_behavior,
            "result": None
        })
    
    def run_all(self) -> list[dict]:
        """Run all registered scenarios."""
        results = []
        for scenario in self.results:
            name = scenario["name"]
            config = scenario["config"]
            test_fn = scenario["test_fn"]
            expected = scenario["expected"]
            
            # Add fault
            self.injector.add_fault(config)
            
            try:
                # Run test
                result = test_fn(self.injector)
                passed = self._evaluate_result(result, expected)
                
                scenario["result"] = {
                    "passed": passed,
                    "result": result,
                    "expected": expected
                }
                logger.info("Scenario '%s': %s", name, "PASSED" if passed else "FAILED")
            except Exception as exc:
                scenario["result"] = {
                    "passed": False,
                    "error": str(exc),
                    "expected": expected
                }
                logger.exception("Scenario '%s' failed with exception", name)
            finally:
                # Clean up
                self.injector.remove_fault(config.fault_type)
            
            results.append(scenario)
        
        return results
    
    def _evaluate_result(self, result: Any, expected: str) -> bool:
        """Evaluate if result matches expected behavior."""
        if expected == "recover":
            return result.get("recovered", False)
        elif expected == "fail":
            return not result.get("recovered", True)
        elif expected == "timeout":
            return result.get("timed_out", False)
        return False
    
    def generate_report(self) -> str:
        """Generate test report."""
        total = len(self.results)
        passed = sum(1 for r in self.results if r["result"]["passed"])
        failed = total - passed
        
        report = [
            "=" * 60,
            "FAULT INJECTION TEST REPORT",
            "=" * 60,
            f"Total scenarios: {total}",
            f"Passed: {passed}",
            f"Failed: {failed}",
            f"Success rate: {passed/total*100:.1f}%",
            "",
        ]
        
        for scenario in self.results:
            result = scenario["result"]
            status = "PASS" if result.get("passed") else "FAIL"
            report.append(f"  {scenario['name']}: {status}")
            if not result.get("passed"):
                report.append(f"    Expected: {scenario['expected']}")
                report.append(f"    Got: {result.get('result', result.get('error'))}")
        
        return "\n".join(report)


@contextmanager
def fault_injection_context(fault_type: FaultType, probability: float = 0.1, 
                            severity: FaultSeverity = FaultSeverity.TRANSIENT):
    """Context manager for temporary fault injection."""
    injector = FaultInjector()
    config = FaultConfig(fault_type=fault_type, probability=probability, 
                         severity=severity)
    injector.add_fault(config)
    try:
        yield injector
    finally:
        injector.remove_fault(fault_type)


# Pre-defined fault scenarios for VaaniCore
def create_standard_fault_scenarios() -> list[dict]:
    """Create standard fault injection scenarios for VaaniCore."""
    return [
        {
            "name": "CRC corruption during simulation",
            "config": FaultConfig(FaultType.CRC_CORRUPTION, FaultSeverity.TRANSIENT, 0.1),
            "test_fn": lambda inj: {"recovered": True},  # Placeholder
            "expected": "recover"
        },
        {
            "name": "Bit flip in MFCC data",
            "config": FaultConfig(FaultType.BIT_FLIP, FaultSeverity.TRANSIENT, 0.05),
            "test_fn": lambda inj: {"recovered": True},  # Placeholder
            "expected": "recover"
        },
        {
            "name": "Frame drop during transmission",
            "config": FaultConfig(FaultType.FRAME_DROP, FaultSeverity.TRANSIENT, 0.05),
            "test_fn": lambda inj: {"recovered": True},  # Placeholder
            "expected": "recover"
        },
        {
            "name": "USB disconnect during transfer",
            "config": FaultConfig(FaultType.USB_DISCONNECT, FaultSeverity.INTERMITTENT, 0.01),
            "test_fn": lambda inj: {"recovered": True},  # Placeholder
            "expected": "recover"
        },
        {
            "name": "Voltage droop during inference",
            "config": FaultConfig(FaultType.VOLTAGE_DROOP, FaultSeverity.TRANSIENT, 0.001),
            "test_fn": lambda inj: {"recovered": True},  # Placeholder
            "expected": "recover"
        },
    ]


if __name__ == "__main__":
    # Demo
    injector = FaultInjector(seed=42)
    injector.add_fault(FaultConfig(FaultType.CRC_CORRUPTION, FaultSeverity.TRANSIENT, 0.5))
    
    # Test frame
    test_frame = b"@1:PINGECA9\n"
    corrupted = injector.inject_crc_corruption(test_frame)
    print(f"Original: {test_frame}")
    print(f"Corrupted: {corrupted}")
    print(f"Stats: {injector.get_stats()}")
    
    # Run standard scenarios
    harness = FaultInjectionHarness(injector)
    for scenario in create_standard_fault_scenarios():
        harness.add_scenario(
            scenario["name"], scenario["config"], 
            scenario["test_fn"], scenario["expected"]
        )
    
    # Run all (will fail since test functions are placeholders)
    # harness.run_all()
    # print(harness.generate_report())
