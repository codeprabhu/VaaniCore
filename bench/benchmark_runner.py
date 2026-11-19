"""Benchmark runner for VaaniCore - virtual and hardware modes."""
from __future__ import annotations
import argparse
import json
import logging
import statistics
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from host.host_agent import HostSession
from host.tools.virtual_device import run as run_virtual_device
from host.protocol import Frame, encode

logger = logging.getLogger(__name__)


@dataclass
class BenchmarkResult:
    """Single benchmark trial result."""
    trial_id: int
    latency_ms: float
    success: bool
    error: str = ""
    label: str = "SIMULATED"  # SIMULATED, TARGET, MEASURED
    timestamp: float = field(default_factory=time.time)
    component_times: dict[str, float] = field(default_factory=dict)


@dataclass
class BenchmarkSummary:
    """Aggregated benchmark statistics."""
    label: str
    count: int
    mean_ms: float
    std_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    min_ms: float
    max_ms: float
    success_rate: float
    total_trials: int
    failed_trials: int


class BenchmarkRunner:
    """Runs benchmarks in virtual or hardware mode."""
    
    def __init__(self, virtual: bool = True, num_trials: int = 30):
        self.virtual = virtual
        self.num_trials = num_trials
        self.results: list[BenchmarkResult] = []
    
    def run_virtual_benchmark(self) -> list[BenchmarkResult]:
        """Run virtual benchmark using the virtual device."""
        logger.info("Starting virtual benchmark: %d trials", self.num_trials)
        results = []
        
        for trial_id in range(self.num_trials):
            start = time.perf_counter()
            
            # Simulate the full pipeline: virtual device -> host -> simulation
            try:
                session = HostSession(virtual=True)
                device = self._create_virtual_device()
                
                # Connect handshake
                connect_frames = session.connect_frames()
                for frame in connect_frames:
                    device.handle(frame)
                
                # Send intent
                intent_frame = Frame(2, "RUN_SIMULATION", {"project": "amplifier", "open": "1"})
                
                # Measure host processing time
                host_start = time.perf_counter()
                responses = session.handle(intent_frame)
                host_latency = (time.perf_counter() - host_start) * 1000
                
                total_latency = (time.perf_counter() - start) * 1000
                
                success = True
                error = ""
                for resp in responses:
                    if resp.verb == "ERR":
                        success = False
                        error = resp.fields.get("code", "unknown")
                
                result = BenchmarkResult(
                    trial_id=trial_id,
                    latency_ms=total_latency,
                    success=success,
                    error=error,
                    label="SIMULATED",
                    component_times={
                        "total": total_latency,
                        "host_processing": host_latency,
                    }
                )
                
            except Exception as exc:
                total_latency = (time.perf_counter() - start) * 1000
                result = BenchmarkResult(
                    trial_id=trial_id,
                    latency_ms=total_latency,
                    success=False,
                    error=str(exc),
                    label="SIMULATED"
                )
            
            results.append(result)
            logger.debug("Trial %d: %.2fms %s", trial_id, total_latency, "OK" if success else "FAILED")
        
        self.results = results
        return results
    
    def _create_virtual_device(self):
        """Create a virtual device for testing."""
        from host.tools.virtual_device import run as run_virtual_device
        from host.session import HostSession
        from firmware.components.context.device_protocol import DeviceContext
        from host.protocol import Frame, encode
        from host.intent_nlu import phrase_to_frame
        
        class MockVirtualDevice:
            def __init__(self):
                self.session = HostSession(virtual=True)
                self.device = DeviceContext()
            
            def handle(self, frame):
                # Simulate device handling
                pass
        
        return MockVirtualDevice()
    
    def run_hardware_benchmark(self) -> list[BenchmarkResult]:
        """Run hardware benchmark (requires physical hardware)."""
        logger.warning("Hardware benchmark not implemented - requires physical hardware")
        return []
    
    def run(self) -> list[BenchmarkResult]:
        """Run the benchmark."""
        if self.virtual:
            return self.run_virtual_benchmark()
        else:
            return self.run_hardware_benchmark()
    
    def compute_summary(self) -> BenchmarkSummary:
        """Compute summary statistics from results."""
        if not self.results:
            return BenchmarkSummary(
                label="EMPTY", count=0, mean_ms=0, std_ms=0,
                p50_ms=0, p95_ms=0, p99_ms=0, min_ms=0, max_ms=0,
                success_rate=0, total_trials=0, failed_trials=0
            )
        
        latencies = [r.latency_ms for r in self.results if r.success]
        failed = sum(1 for r in self.results if not r.success)
        
        if not latencies:
            latencies = [0]
        
        return BenchmarkSummary(
            label=self.results[0].label if self.results else "UNKNOWN",
            count=len(latencies),
            mean_ms=statistics.mean(latencies),
            std_ms=statistics.stdev(latencies) if len(latencies) > 1 else 0,
            p50_ms=statistics.median(latencies),
            p95_ms=self._percentile(latencies, 95),
            p99_ms=self._percentile(latencies, 99),
            min_ms=min(latencies),
            max_ms=max(latencies),
            success_rate=len(latencies) / len(self.results) if self.results else 0,
            total_trials=len(self.results),
            failed_trials=len(self.results) - len(latencies)
        )
    
    def _percentile(self, data: list[float], percentile: int) -> float:
        """Compute percentile."""
        if not data:
            return 0.0
        sorted_data = sorted(data)
        idx = int(len(sorted_data) * percentile / 100)
        return sorted_data[min(idx, len(sorted_data) - 1)]
    
    def save_results(self, output_path: Path) -> None:
        """Save results to JSON."""
        data = {
            "label": self.results[0].label if self.results else "UNKNOWN",
            "trials": [
                {
                    "trial_id": r.trial_id,
                    "latency_ms": r.latency_ms,
                    "success": r.success,
                    "error": r.error,
                    "label": r.label,
                    "timestamp": r.timestamp,
                    "component_times": r.component_times
                }
                for r in self.results
            ],
            "summary": self.compute_summary().__dict__
        }
        output_path.write_text(json.dumps(data, indent=2))
        logger.info("Results saved to %s", output_path)


def run_benchmarks(virtual: bool = True, num_trials: int = 30, output: str = None) -> BenchmarkSummary:
    """Run benchmarks and return summary."""
    runner = BenchmarkRunner(virtual=virtual, num_trials=num_trials)
    runner.run()
    summary = runner.compute_summary()
    
    if output:
        Path(output).write_text(json.dumps({
            "summary": runner.compute_summary().__dict__,
            "trials": [r.__dict__ for r in runner.results]
        }, indent=2))
    
    return summary


def main():
    parser = argparse.ArgumentParser(description="VaaniCore Benchmark Runner")
    parser.add_argument("--virtual", action="store_true", default=True, help="Run virtual benchmark")
    parser.add_argument("--num-trials", type=int, default=30, help="Number of trials")
    parser.add_argument("--output", type=str, help="Output JSON file")
    args = parser.parse_args()
    
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
    
    summary = run_benchmarks(virtual=args.virtual, num_trials=args.num_trials, output=args.output)
    
    print("\n=== Benchmark Summary ===")
    print(f"Label: {summary.label}")
    print(f"Trials: {summary.total_trials} ({summary.failed_trials} failed)")
    print(f"Success rate: {summary.success_rate:.1%}")
    print(f"Latency (ms): mean={summary.mean_ms:.2f}, std={summary.std_ms:.2f}")
    print(f"  p50={summary.p50_ms:.2f}, p95={summary.p95_ms:.2f}, p99={summary.p99_ms:.2f}")
    print(f"  min={summary.min_ms:.2f}, max={summary.max_ms:.2f}")


if __name__ == "__main__":
    main()