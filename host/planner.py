"""Task planner with LLM integration and deterministic verification."""
from __future__ import annotations
import json
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

from host.memory import get_global_memory
from host.protocol import Frame, encode

logger = logging.getLogger(__name__)


class ActionType(Enum):
    OPEN_PROJECT = "OPEN_PROJECT"
    RUN_SIMULATION = "RUN_SIMULATION"
    SHOW_RESULT = "SHOW_RESULT"
    CLOSE_PROJECT = "CLOSE_PROJECT"
    PING = "PING"


@dataclass
class PlannedAction:
    """A single planned action with verification requirements."""
    action_type: ActionType
    params: dict[str, Any]
    preconditions: list[str] = field(default_factory=list)
    expected_result: dict = field(default_factory=dict)
    requires_confirmation: bool = False
    rollback_action: Optional[dict] = None


@dataclass
class Plan:
    """A sequence of planned actions."""
    actions: list[PlannedAction]
    goal: str
    context: dict = field(default_factory=dict)
    
    def to_json(self) -> str:
        return json.dumps({
            "goal": self.goal,
            "context": self.context,
            "actions": [
                {
                    "action_type": a.action_type.value,
                    "params": a.params,
                    "preconditions": a.preconditions,
                    "expected_result": a.expected_result,
                    "requires_confirmation": a.requires_confirmation,
                    "rollback_action": a.rollback_action
                }
                for a in self.actions
            ]
        })


class Planner:
    """Task planner with LLM integration and deterministic verification."""
    
    def __init__(self, llm_client=None):
        self.llm_client = llm_client
        self.memory = get_global_memory()
        
        # Action schemas for validation
        self.action_schemas = {
            ActionType.OPEN_PROJECT: {
                "required": ["project"],
                "optional": [],
                "risky": False
            },
            ActionType.RUN_SIMULATION: {
                "required": ["project"],
                "optional": ["open"],
                "risky": False
            },
            ActionType.SHOW_RESULT: {
                "required": [],
                "optional": [],
                "risky": False
            },
            ActionType.CLOSE_PROJECT: {
                "required": ["project"],
                "optional": [],
                "risky": True
            },
            ActionType.PING: {
                "required": [],
                "optional": [],
                "risky": False
            }
        }
    
    def plan_from_intent(self, intent_frame, context: dict = None) -> Plan:
        """Convert an intent frame into a verified plan."""
        context = context or {}
        verb = intent_frame.verb
        fields = intent_frame.fields
        
        if verb == "PING":
            return Plan(goal="Health check", actions=[
                PlannedAction(ActionType.PING, {})
            ])
        
        elif verb == "OPEN_PROJECT":
            project = fields.get("project", "")
            return Plan(goal=f"Open project {project}", actions=[
                PlannedAction(ActionType.OPEN_PROJECT, {"project": project})
            ])
        
        elif verb == "RUN_SIMULATION":
            project = fields.get("project", "")
            open_flag = fields.get("open") == "1"
            return Plan(goal=f"Run simulation for {project}", actions=[
                PlannedAction(ActionType.OPEN_PROJECT, {"project": project}) if open_flag else None,
                PlannedAction(ActionType.RUN_SIMULATION, {"project": fields.get("project", "")})
            ])
        
        elif verb == "SHOW_RESULT":
            return Plan(goal="Show last simulation result", actions=[
                PlannedAction(ActionType.SHOW_RESULT, {})
            ])
        
        elif verb == "CLOSE_PROJECT":
            return Plan(
                goal="Close project",
                actions=[PlannedAction(ActionType.CLOSE_PROJECT, {"project": "LAST"}, requires_confirmation=True)]
            )
        
        # Unknown intent - return empty plan
        return Plan(goal="Unknown intent", actions=[])
    
    def verify_plan(self, plan: Plan) -> tuple[bool, list[str]]:
        """Verify a plan against schemas and constraints."""
        errors = []
        
        for i, action in enumerate(plan.actions):
            schema = self.action_schemas.get(action.action_type)
            if not schema:
                errors.append(f"Action {i}: Unknown action type {action.action_type}")
                continue
            
            # Check required params
            for req in schema.get("required", []):
                if req not in action.params or not action.params[req]:
                    errors.append(f"Action {i}: Missing required param '{req}'")
            
            # Check for unknown params
            allowed = set(schema.get("required", [])) | set(schema.get("optional", []))
            for param in action.params:
                if param not in allowed:
                    errors.append(f"Action {i}: Unknown parameter '{param}'")
            
            # Check confirmation requirement
            if schema.get("risky", False) and not action.requires_confirmation:
                errors.append(f"Action {i}: Risky action requires confirmation")
        
        return len(errors) == 0, errors
    
    def enrich_with_context(self, plan: Plan, context: dict) -> Plan:
        """Enrich plan with contextual information from memory."""
        # Resolve LAST/YESTERDAY references
        for action in plan.actions:
            if action.params.get("project") in ("LAST", "YESTERDAY"):
                memory = get_global_memory()
                if action.params["project"] == "LAST":
                    last_event = self.memory.resolve_last()
                    if last_event:
                        action.params["project"] = last_event.get("project", "")
                elif action.params["project"] == "YESTERDAY":
                    import time
                    yesterday = self.memory.resolve_yesterday()
                    if yesterday:
                        action.params["project"] = yesterday.get("project", "")
        
        return plan
    
    def execute_plan(self, plan: Plan, confirm_callback=None) -> list[dict]:
        """Execute a verified plan step by step."""
        from host.host_agent import dispatch
        from host.protocol import Frame
        
        results = []
        seq = 1
        
        for action in plan.actions:
            # Verify preconditions
            for precond in action.preconditions:
                # TODO: Implement precondition checking
                pass
            
            # Check confirmation for risky actions
            if action.requires_confirmation:
                if not self._request_confirmation(action):
                    return [{"error": "Confirmation denied", "action": action.action_type.value}]
            
            # Build frame
            frame = Frame(seq=seq, verb=action.action_type.value, fields=action.params)
            seq += 1
            
            # Execute via host agent dispatch
            # This would need integration with the host agent's dispatch
            # For now, return the frame that would be sent
            results.append({
                "action": action.action_type.value,
                "frame": encode(action.to_frame()) if hasattr(action, 'to_frame') else str(action),
                "status": "planned"
            })
        
        return plan.actions
    
    def _request_confirmation(self, action: PlannedAction) -> bool:
        """Request user confirmation for risky actions."""
        # In a real implementation, this would prompt the user
        # For now, assume confirmed in virtual mode
        return True


# Convenience functions for common planning patterns
def create_open_project_plan(project: str) -> dict:
    """Create a plan to open a project."""
    return {
        "goal": f"Open project {project}",
        "actions": [
            {"action_type": "OPEN_PROJECT", "params": {"project": project}}
        ]
    }


def create_run_simulation_plan(project: str, open_first: bool = True) -> dict:
    """Create a plan to run a simulation."""
    actions = []
    if open_first:
        actions.append({"action_type": "OPEN_PROJECT", "params": {"project": project}})
    actions.append({"action_type": "RUN_SIMULATION", "params": {"project": project}})
    return {"goal": f"Run simulation for {project}", "actions": actions}


def create_show_result_plan() -> dict:
    """Create a plan to show last result."""
    return {
        "goal": "Show last simulation result",
        "actions": [{"action_type": "SHOW_RESULT", "params": {}}]
    }


if __name__ == "__main__":
    # Simple test
    planner = Planner()
    plan = planner.plan_from_intent(
        type('Frame', (), {'verb': 'RUN_SIMULATION', 'fields': {'project': 'amplifier', 'open': '1'}})(),
        {}
    )
    print(f"Plan: {plan.goal}")
    for a in plan.actions:
        print(f"  - {a.action_type.value}: {a.params}")
    valid, errors = planner.verify_plan(plan)
    print(f"Valid: {valid}, Errors: {errors}")


if __name__ == "__main__":
    # Simple test
    planner = Planner()
    plan = planner.plan_from_intent(
        type('Frame', (), {'verb': 'RUN_SIMULATION', 'fields': {'project': 'amplifier', 'open': '1'}})(),
        {}
    )
    print(f"Plan: {plan.goal}")
    for a in plan.actions:
        print(f"  - {a.action_type.value}: {a.params}")
    valid, errors = planner.verify_plan(plan)
    print(f"Valid: {valid}, Errors: {errors}")