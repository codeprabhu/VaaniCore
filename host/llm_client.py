"""Local LLM client abstraction for VaaniCore agent runtime."""
from __future__ import annotations
import json
import logging
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Iterator
from pathlib import Path

logger = logging.getLogger(__name__)


class LLMBackend(Enum):
    """Supported LLM backends."""
    LLAMA_CPP = "llama_cpp"
    OLLAMA = "ollama"
    MOCK = "mock"


@dataclass
class LLMConfig:
    """Configuration for LLM client."""
    backend: LLMBackend = LLMBackend.MOCK
    model_path: str = ""
    model_name: str = ""
    n_ctx: int = 4096
    n_threads: int = 4
    n_gpu_layers: int = 0
    temperature: float = 0.1
    top_p: float = 0.9
    max_tokens: int = 512
    timeout: float = 30.0
    # Ollama specific
    ollama_host: str = "http://localhost:11434"
    # llama_cpp specific
    n_batch: int = 512
    verbose: bool = False


@dataclass
class LLMResponse:
    """Response from LLM."""
    text: str
    tokens_used: int = 0
    latency_ms: float = 0.0
    finish_reason: str = "stop"


class LLMClient(ABC):
    """Abstract base class for LLM clients."""
    
    def __init__(self, config: LLMConfig):
        self.config = config
        self.logger = logging.getLogger(f"{__name__}.{self.__class__.__name__}")
    
    @abstractmethod
    def generate(self, prompt: str, **kwargs) -> LLMResponse:
        """Generate text from prompt."""
        pass
    
    @abstractmethod
    def generate_stream(self, prompt: str, **kwargs) -> Iterator[str]:
        """Generate text stream from prompt."""
        pass
    
    @abstractmethod
    def is_available(self) -> bool:
        """Check if the backend is available."""
        pass
    
    def health_check(self) -> bool:
        """Perform health check."""
        try:
            resp = self.generate("Hello", max_tokens=10)
            return len(resp.text) > 0
        except Exception:
            return False


class MockLLMClient(LLMClient):
    """Mock LLM client for testing and development."""
    
    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self.call_count = 0
    
    def is_available(self) -> bool:
        return True
    
    def generate(self, prompt: str, **kwargs) -> LLMResponse:
        self.call_count += 1
        start = time.time()
        
        # Simple mock responses based on prompt content
        prompt_lower = prompt.lower()
        
        if "plan" in prompt.lower() and "amplifier" in prompt.lower():
            response = json.dumps({
                "actions": [
                    {"action_type": "OPEN_PROJECT", "params": {"project": "amplifier"}},
                    {"action_type": "RUN_SIMULATION", "params": {"project": "amplifier", "open": "1"}}
                ]
            }, ensure_ascii=False)
        elif "plan" in prompt.lower() and "filter" in prompt.lower():
            response = json.dumps({
                "actions": [
                    {"action_type": "OPEN_PROJECT", "params": {"project": "filter"}},
                    {"action_type": "RUN_SIMULATION", "params": {"project": "filter", "open": "1"}}
                ]
            }, ensure_ascii=False)
        elif "plan" in prompt.lower() and "regulator" in prompt.lower():
            response = json.dumps({
                "actions": [
                    {"action_type": "OPEN_PROJECT", "params": {"project": "regulator"}},
                    {"action_type": "RUN_SIMULATION", "params": {"project": "regulator", "open": "1"}}
                ]
            }, ensure_ascii=False)
        elif "show" in prompt.lower() and "result" in prompt.lower():
            response = json.dumps({
                "actions": [{"action_type": "SHOW_RESULT", "params": {}}]
            }, ensure_ascii=False)
        elif "last" in prompt.lower():
            response = json.dumps({
                "actions": [
                    {"action_type": "OPEN_PROJECT", "params": {"project": "LAST"}},
                    {"action_type": "RUN_SIMULATION", "params": {"project": "LAST", "open": "1"}}
                ]
            }, ensure_ascii=False)
        elif "yesterday" in prompt.lower():
            response = json.dumps({
                "actions": [
                    {"action_type": "OPEN_PROJECT", "params": {"project": "YESTERDAY"}},
                    {"action_type": "RUN_SIMULATION", "params": {"project": "YESTERDAY", "open": "1"}}
                ]
            }, ensure_ascii=False)
        elif "cancel" in prompt.lower() or "stop" in prompt.lower():
            response = json.dumps({
                "actions": [{"action_type": "CANCEL", "params": {}}]
            }, ensure_ascii=False)
        elif "confirm" in prompt.lower() or "yes" in prompt.lower():
            response = json.dumps({
                "actions": [{"action_type": "CONFIRM", "params": {}}]
            }, ensure_ascii=False)
        else:
            # Generic planning response
            response = json.dumps({
                "actions": [
                    {"action_type": "PING", "params": {}}
                ]
            }, ensure_ascii=False)
        
        latency = (time.time() - start) * 1000
        return LLMResponse(
            text=response,
            tokens_used=len(response) // 4,
            latency_ms=(time.time() - start) * 1000,
            finish_reason="stop"
        )
    
    def generate_stream(self, prompt: str, **kwargs) -> Iterator[str]:
        response = self.generate(prompt)
        # Simulate streaming by yielding chunks
        text = response.text
        chunk_size = 20
        for i in range(0, len(text), chunk_size):
            yield text[i:i+chunk_size]
            time.sleep(0.01)
    
    def is_available(self) -> bool:
        return True


class OllamaClient(LLMClient):
    """Ollama HTTP API client."""
    
    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self.base_url = config.ollama_host.rstrip("/")
        self.model = config.model_name
    
    def is_available(self) -> bool:
        try:
            import requests
            resp = requests.get(f"{self.base_url}/api/tags", timeout=5)
            return resp.status_code == 200
        except Exception:
            return False
    
    def generate(self, prompt: str, **kwargs) -> LLMResponse:
        import requests
        start = time.time()
        
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": self.config.temperature,
                "top_p": self.config.top_p,
                "num_predict": kwargs.get("max_tokens", self.config.max_tokens),
                "num_ctx": self.config.n_ctx,
            }
        }
        
        try:
            resp = requests.post(
                f"{self.base_url}/api/generate",
                json=payload,
                timeout=self.config.timeout
            )
            resp.raise_for_status()
            data = resp.json()
            
            latency = (time.time() - start) * 1000
            return LLMResponse(
                text=data.get("response", ""),
                tokens_used=data.get("eval_count", 0),
                latency_ms=latency,
                finish_reason=data.get("done_reason", "stop")
            )
        except Exception as exc:
            self.logger.error("Ollama generation failed: %s", exc)
            raise
    
    def generate_stream(self, prompt: str, **kwargs) -> Iterator[str]:
        import requests
        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": True,
            "options": {
                "temperature": self.config.temperature,
                "top_p": self.config.top_p,
                "num_predict": kwargs.get("max_tokens", self.config.max_tokens),
                "num_ctx": self.config.n_ctx,
            }
        }
        
        try:
            with requests.post(
                f"{self.base_url}/api/generate",
                json=payload,
                stream=True,
                timeout=self.config.timeout
            ) as resp:
                resp.raise_for_status()
                for line in resp.iter_lines():
                    if line:
                        try:
                            data = json.loads(line)
                            if "response" in data:
                                yield data["response"]
                        except json.JSONDecodeError:
                            continue
        except Exception as exc:
            self.logger.error("Ollama stream failed: %s", exc)
            raise


class LlamaCppClient(LLMClient):
    """llama.cpp Python bindings client."""
    
    def __init__(self, config: LLMConfig):
        super().__init__(config)
        self.llm = None
        self._load_model()
    
    def _load_model(self):
        try:
            from llama_cpp import Llama
            self.llm = Llama(
                model_path=self.config.model_path,
                n_ctx=self.config.n_ctx,
                n_threads=self.config.n_threads,
                n_gpu_layers=self.config.n_gpu_layers,
                n_batch=self.config.n_batch,
                verbose=self.config.verbose,
            )
            self.logger.info("Loaded llama.cpp model: %s", self.config.model_path)
        except ImportError:
            self.logger.error("llama_cpp not installed")
            raise
        except Exception as exc:
            self.logger.error("Failed to load model: %s", exc)
            raise
    
    def is_available(self) -> bool:
        return self.llm is not None
    
    def generate(self, prompt: str, **kwargs) -> LLMResponse:
        if not self.llm:
            raise RuntimeError("Model not loaded")
        
        start = time.time()
        
        try:
            output = self.llm(
                prompt,
                max_tokens=kwargs.get("max_tokens", self.config.max_tokens),
                temperature=self.config.temperature,
                top_p=self.config.top_p,
                stop=kwargs.get("stop", ["</s>", "\n\n"]),
                echo=False,
            )
            
            text = output["choices"][0]["text"]
            tokens = output["usage"]["total_tokens"] if "usage" in output else 0
            
            return LLMResponse(
                text=text,
                tokens_used=tokens,
                latency_ms=(time.time() - start) * 1000,
                finish_reason="stop"
            )
        except Exception as exc:
            self.logger.error("llama.cpp generation failed: %s", exc)
            raise
    
    def generate_stream(self, prompt: str, **kwargs) -> Iterator[str]:
        if not self.llm:
            raise RuntimeError("Model not loaded")
        
        try:
            for chunk in self.llm(
                prompt,
                max_tokens=kwargs.get("max_tokens", self.config.max_tokens),
                temperature=self.config.temperature,
                top_p=self.config.top_p,
                stream=True,
            ):
                text = chunk["choices"][0]["text"]
                if text:
                    yield text
        except Exception as exc:
            self.logger.error("llama.cpp stream failed: %s", exc)
            raise
    
    def is_available(self) -> bool:
        return self.llm is not None


def create_llm_client(config: LLMConfig) -> LLMClient:
    """Factory function to create LLM client based on config."""
    if config.backend == LLMBackend.LLAMA_CPP:
        return LlamaCppClient(config)
    elif config.backend == LLMBackend.OLLAMA:
        return OllamaClient(config)
    else:
        return MockLLMClient(config)


class LLMManager:
    """Manages LLM client lifecycle and provides high-level interface."""
    
    def __init__(self, config: LLMConfig = None):
        self.config = config or LLMConfig()
        self.client: Optional[LLMClient] = None
        self.logger = logging.getLogger(__name__)
    
    def initialize(self) -> bool:
        """Initialize the LLM client."""
        try:
            self.client = create_llm_client(self.config)
            if self.client.is_available():
                self.logger.info("LLM client initialized: %s", type(self.client).__name__)
                return True
            else:
                self.logger.warning("LLM client not available: %s", type(self.client).__name__)
                return False
        except Exception as exc:
            self.logger.error("Failed to initialize LLM client: %s", exc)
            # Fallback to mock
            self.config.backend = LLMBackend.MOCK
            self.client = create_llm_client(self.config)
            return self.client.is_available()
    
    def generate(self, prompt: str, **kwargs) -> LLMResponse:
        if not self.client:
            raise RuntimeError("LLM client not initialized")
        return self.client.generate(prompt, **kwargs)
    
    def generate_stream(self, prompt: str, **kwargs) -> Iterator[str]:
        if not self.client:
            raise RuntimeError("LLM client not initialized")
        return self.client.generate_stream(prompt, **kwargs)
    
    def health_check(self) -> bool:
        if not self.client:
            return False
        return self.client.health_check()
    
    def get_client_info(self) -> dict:
        if not self.client:
            return {"status": "not_initialized"}
        return {
            "backend": self.config.backend.value,
            "model": self.config.model_path or self.config.model_name,
            "available": self.client.is_available(),
            "config": {
                "n_ctx": self.config.n_ctx,
                "temperature": self.config.temperature,
                "max_tokens": self.config.max_tokens,
            }
        }


def create_default_llm_manager() -> LLMManager:
    """Create LLM manager with auto-detected backend."""
    config = LLMConfig()
    
    # Try to auto-detect available backend
    # Check for Ollama
    try:
        import requests
        resp = requests.get("http://localhost:11434/api/tags", timeout=2)
        if resp.status_code == 200:
            data = resp.json()
            models = [m["name"] for m in data.get("models", [])]
            if models:
                return LLMManager(LLMConfig(
                    backend=LLMBackend.OLLAMA,
                    model_name=models[0],
                ))
    except Exception:
        pass
    
    # Check for llama.cpp model file
    model_paths = [
        Path("models/llama-2-7b-chat.Q4_K_M.gguf"),
        Path("models/llama-2-7b-chat.Q8_0.gguf"),
        Path("models/mistral-7b-instruct.Q4_K_M.gguf"),
    ]
    for path in model_paths:
        if path.exists():
            return LLMManager(LLMConfig(
                backend=LLMBackend.LLAMA_CPP,
                model_path=str(path),
            ))
    
    # Fallback to mock
    return LLMManager(LLMConfig(backend=LLMBackend.MOCK))


if __name__ == "__main__":
    # Demo
    logging.basicConfig(level=logging.INFO)
    
    manager = create_default_llm_manager()
    if manager.initialize():
        print("LLM Manager initialized:", manager.get_client_info())
        
        # Test generation
        prompt = "Plan: open the amplifier project and run the simulation"
        response = manager.generate(f"Plan: {prompt}\nOutput JSON:")
        print(f"Response: {response.text}")
        print(f"Latency: {response.latency_ms:.1f}ms, Tokens: {response.tokens_used}")
    else:
        print("Failed to initialize LLM")