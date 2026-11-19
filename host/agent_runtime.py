"""Agent runtime: integrates LLM, planner, executor, and memory."""
from __future__ import annotations
import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Callable
from collections import deque

from host.protocol import Frame, encode, decode
from host.session import HostSession
from host.memory import get_global_memory
from host.planner import Planner, Plan, PlannedAction, ActionType
from host.llm_client import LLMManager, LLMConfig, LLMBackend

logger = logging.getLogger(__name__)


class ExecutionStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class ActionResult:
    """Result of executing an action."""
    action_type: str
    success: bool
    result: dict = field(default_factory=dict)
    error: str = ""
    latency_ms: float = 0.0


@dataclass
class ExecutionContext:
    """Context for task execution."""
    session_id: str
    user_intent: str
    plan: 'Plan'
    current_action_idx: int = 0
    completed_actions: list = field(default_factory=list)
    status: str = "pending"
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


class AgentRuntime:
    """Main agent runtime integrating LLM, planner, executor, and memory."""
    
    def __init__(self, llm_manager=None, session=None):
        self.llm_manager = llm_manager
        self.planner = Planner()
        self.memory = get_global_memory()
        self.session = session or HostSession(virtual=True)
        self.execution_history: list = []
        self.current_context: Optional['ExecutionContext'] = None
        
        # Callbacks
        self.on_action_start: Optional[Callable] = None
        self.on_action_complete: Optional[Callable] = None
        self.on_error: Optional[Callable] = None
        self.on_plan_created: Optional[Callable] = None
        
        self.logger = logging.getLogger(__name__)
    
    def process_intent(self, intent_frame, context: dict = None) -> dict:
        """Process an intent frame through the full pipeline."""
        # Create execution context
        self.current_context = ExecutionContext(
            session_id=str(time.time()),
            user_intent=context.get('raw_phrase', 'unknown') if context else 'unknown',
            plan=None
        )
        
        # Convert intent frame to planner input
        intent_text = context.get('raw_phrase', 'unknown') if context else 'unknown'
        
        # Create a mock frame for the planner
        from host.protocol import Frame
        intent_frame_obj = type('Frame', (), {
            'verb': context.get('verb', 'unknown'),
            'fields': context.get('fields', {})
        })()
        
        # Generate plan
        plan = self.planner.plan_from_intent(
            type('Frame', (), {'verb': context.get('verb', 'unknown'), 'fields': context.get('fields', {})})(),
            context or {}
        )
        
        self.current_context.plan = plan
        self.current_context.updated_at = time.time()
        
        if self.on_plan_created:
            self.on_plan_created(plan)
        
        # Verify plan
        valid, errors = self.planner.verify_plan(plan)
        if not valid:
            return {
                "success": False,
                "error": f"Plan verification failed: {errors}",
                "plan": str(plan)
            }
        
        # Enrich plan with context (LAST/YESTERDAY resolution)
        plan = self.planner.enrich_with_context(plan, {})
        
        # Execute plan
        return self.execute_plan(plan)
    
    def execute_plan(self, plan) -> dict:
        """Execute a plan step by step."""
        results = []
        session = HostSession(virtual=True)
        
        for i, action in enumerate(plan.actions):
            # Check preconditions
            for precond in action.preconditions:
                if not self._check_precondition(action, precond):
                    return {
                        "success": False,
                        "error": f"Precondition failed: {precond}",
                        "completed": [r['action_type'] for r in results]
                    }
            
            # Check confirmation for risky actions
            if action.requires_confirmation:
                if not self._request_confirmation(action):
                    return {
                        "success": False,
                        "error": "Confirmation denied",
                        "completed": [r['action_type'] for r in results]
                    }
            
            # Execute action
            start_time = time.time()
            self._on_action_start(action)
            
            try:
                result = self._execute_action(action)
                latency_ms = (time.time() - start_time) * 1000
                
                action_result = ActionResult(
                    action_type=action.action_type.value,
                    success=True,
                    result=result,
                    latency_ms=(time.time() - start_time) * 1000
                )
                
                # Record in history
                self.execution_history.append({
                    'action': action.action_type.value,
                    'params': action.params,
                    'result': result,
                    'latency_ms': latency_ms,
                    'timestamp': time.time()
                })
                
                # Update session with result
                from host.protocol import Frame
                frame = type('Frame', (), {
                    'verb': action.action_type.value,
                    'fields': action.params,
                    'seq': 1
                })()
                
                # Use session to process
                responses = HostSession(virtual=True).handle(
                    type('Frame', (), {'verb': action.action_type.value, 'fields': action.params, 'seq': 1})()
                )
                
                # Extract host response
                for resp in responses:
                    if resp.verb == 'DONE':
                        break
                
                self._on_action_complete(action, result)
                
            except Exception as exc:
                latency_ms = (time.time() - start_time) * 1000
                action_result = ActionResult(
                    action_type=action.action_type.value,
                    success=False,
                    error=str(exc),
                    latency_ms=(time.time() - start_time) * 1000
                )
                self._on_error(action, exc)
                return {
                    "success": False,
                    "error": str(exc),
                    "completed": [r['action_type'] for r in results]
                }
        
        return {
            "success": True,
            "results": [
                {
                    "action_type": r.get('action'),
                    "success": True,
                    "result": r.get('result'),
                    "latency_ms": r.get('latency_ms')
                }
                for r in self.execution_history
            ]
        }
    
    def _execute_action(self, action) -> dict:
        """Execute a single action."""
        from host.host_agent import dispatch
        from host.protocol import Frame
        
        # Build frame
        frame = type('Frame', (), {
            'verb': action.action_type.value,
            'fields': action.params,
            'seq': 1
        })()
        
        # Use the host agent's dispatch
        response = dispatch(frame, confirm=True, virtual=True)
        
        if response.verb == 'ERR':
            raise RuntimeError(f"Action failed: {response.fields.get('code', 'unknown')}")
        
        return dict(response.fields)
    
    def _check_precondition(self, action, precondition: str) -> bool:
        """Check if a precondition is met."""
        # For now, always return True
        # In a real implementation, this would check actual conditions
        return True
    
    def _request_confirmation(self, action) -> bool:
        """Request confirmation for risky actions."""
        # In virtual mode, auto-confirm
        return True
    
    def _on_action_start(self, action):
        if self.on_action_start:
            self.on_action_start(action)
        logger.info("Starting action: %s", action.action_type.value)
    
    def _on_action_complete(self, action, result):
        if self.on_action_complete:
            self.on_action_complete(action, result)
        logger.info("Completed action: %s", action.action_type.value)
    
    def _on_error(self, action, exc):
        if self.on_error:
            self.on_error(action, exc)
        logger.error("Action failed: %s - %s", action.action_type.value, exc)
    
    def get_execution_history(self) -> list:
        return self.execution_history
    
    def clear_history(self):
        self.execution_history.clear()


class Agent:
    """High-level agent interface combining all components."""
    
    def __init__(self, llm_config=None):
        self.llm_manager = LLMManager() if llm_config is None else LLMManager(llm_config)
        self.runtime = AgentRuntime(llm_manager=self.llm_manager)
        self.memory = get_global_memory()
        self.planner = Planner()
        
        # Initialize LLM
        self.llm_manager.initialize()
    
    def process_command(self, phrase: str, context: dict = None) -> dict:
        """Process a natural language command."""
        # Convert phrase to intent frame
        from host.intent_nlu import phrase_to_frame
        intent_frame = phrase_to_frame(phrase, seq=1)
        
        context = context or {}
        context['verb'] = intent_frame.verb
        context['fields'] = intent_frame.fields
        context['raw_phrase'] = phrase
        
        # Process through runtime
        return self.process_intent(intent_frame, context)
    
    def process_intent(self, intent_frame, context: dict = None) -> dict:
        """Process an intent frame through the full pipeline."""
        from host.protocol import Frame
        
        # Create frame for session
        frame = type('Frame', (), {
            'verb': intent_frame.verb,
            'fields': intent_frame.fields,
            'seq': 1
        })()
        
        # Use runtime
        runtime = AgentRuntime(
            llm_manager=self.llm_manager,
            session=HostSession(virtual=True)
        )
        
        context = context or {}
        context['verb'] = intent_frame.verb
        context['fields'] = intent_frame.fields
        context['raw_phrase'] = context.get('raw_phrase', '')
        
        return runtime.process_intent(frame, context)
    
    def get_memory(self):
        return self.memory
    
    def get_history(self) -> list:
        return self.runtime.execution_history if self.runtime else []


if __name__ == "__main__":
    # Demo
    logging.basicConfig(level=logging.INFO)
    
    agent = Agent()
    print("Agent initialized:", agent.llm_manager.get_client_info())
    
    # Test commands
    test_commands = [
        "open the amplifier project and run the simulation",
        "show the result",
        "run the simulation on the filter",
        "cancel that"
    ]
    
    for cmd in test_commands:
        print(f"\n>>> {cmd}")
        result = agent.process_command(cmd)
        print(f"Result: {json.dumps(result, indent=2)}")