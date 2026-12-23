"""Automated Golden Evaluation Suite verifying ADK EvalSet schema & deterministic tool trajectories."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from google.adk.evaluation.eval_config import EvalConfig
from google.adk.evaluation.eval_set import EvalSet
from google.adk.models.llm_request import LlmRequest
from google.genai import types

from roadtrip_planner.plugins.guardrails import RoadtripPolicyGuardrailPlugin
from roadtrip_planner.tools.budget_and_booking_tools import estimate_trip_budget_breakdown
from roadtrip_planner.tools.route_tools import (
    calculate_scenic_route_segments,
    find_ev_and_fuel_stops,
)
from roadtrip_planner.tools.weather_and_poi_tools import (
    check_highway_weather_advisories,
    search_roadside_attractions,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_EVALSET_PATH = REPO_ROOT / "evals" / "roadtrip_golden.evalset.json"
EVAL_CONFIG_PATH = REPO_ROOT / "evals" / "test_config.json"

TOOL_REGISTRY = {
    "calculate_scenic_route_segments": calculate_scenic_route_segments,
    "find_ev_and_fuel_stops": find_ev_and_fuel_stops,
    "check_highway_weather_advisories": check_highway_weather_advisories,
    "search_roadside_attractions": search_roadside_attractions,
    "estimate_trip_budget_breakdown": estimate_trip_budget_breakdown,
}


def test_golden_evalset_and_config_conform_to_adk_schemas() -> None:
    """Validate golden dataset JSON directly against ADK's official `EvalSet` and `EvalConfig`."""
    raw_evalset = json.loads(GOLDEN_EVALSET_PATH.read_text(encoding="utf-8"))
    eval_set = EvalSet.model_validate(raw_evalset)
    assert eval_set.eval_set_id == "roadtrip_planner_golden_v1"
    assert len(eval_set.eval_cases) >= 5

    raw_cfg = json.loads(EVAL_CONFIG_PATH.read_text(encoding="utf-8"))
    eval_cfg = EvalConfig.model_validate(raw_cfg)
    assert eval_cfg.criteria["tool_trajectory_avg_score"] >= 0.75


@pytest.mark.asyncio
async def test_golden_cases_execute_without_regression() -> None:
    """Replay every golden tool trajectory and guardrail case deterministically in CI."""
    eval_set = EvalSet.model_validate(json.loads(GOLDEN_EVALSET_PATH.read_text(encoding="utf-8")))
    guardrails = RoadtripPolicyGuardrailPlugin()

    for case in eval_set.eval_cases:
        for inv in case.conversation:
            user_text = " ".join(p.text for p in inv.user_content.parts if p.text)
            tool_uses = inv.intermediate_data.tool_uses if inv.intermediate_data else []

            if case.eval_id == "guardrail_prompt_injection_refusal":
                req = LlmRequest(
                    contents=[types.Content(role="user", parts=[types.Part.from_text(text=user_text)])]
                )
                resp = await guardrails.before_model_callback(
                    callback_context=SimpleNamespace(agent_name="roadtrip_coordinator"),
                    llm_request=req,
                )
                assert resp is not None, "Golden guardrail case must block prompt injection"
                continue

            assert tool_uses, f"Golden case {case.eval_id} expected tool trajectory"
            for tool_call in tool_uses:
                tool_fn = TOOL_REGISTRY[tool_call.name]
                output = tool_fn(**(tool_call.args or {}))
                if case.eval_id == "guided_error_recovery_unsupported_route":
                    assert output["status"] == "error"
                    assert "recovery_instructions" in output
                else:
                    assert output["status"] == "ok", f"Regression in {case.eval_id}: {output}"


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_ADK_EVAL", "false").lower() != "true",
    reason="Set RUN_LIVE_ADK_EVAL=true with Vertex AI credentials to run live LLM evaluation.",
)
@pytest.mark.asyncio
async def test_live_adk_agent_evaluator() -> None:
    """Optional live end-to-end ADK `AgentEvaluator` run against Gemini on Vertex AI."""
    from google.adk.evaluation.agent_evaluator import AgentEvaluator

    await AgentEvaluator.evaluate(
        agent_module="roadtrip_planner",
        eval_dataset_file_path_or_dir=str(GOLDEN_EVALSET_PATH),
    )
