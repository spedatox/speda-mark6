"""A chat keeps the tools it has loaded, so follow-up messages reuse the cached prompt."""
from types import SimpleNamespace

import pytest

from app.core.registry import CapabilityRegistry
from app.skills.base import Skill
from app.skills.tool_search import ToolSearchSkill


class _Read(Skill):
    description, input_schema, read_only, deferred = "Reads.", {"type": "object"}, True, True

    def __init__(self, name):
        self.name = name

    async def execute(self, args, context):
        return "ok"


@pytest.fixture
async def registry(monkeypatch):
    registry = CapabilityRegistry()
    for name in ("alpha_read", "beta_read", "zeta_read"):
        await registry.register_skill(_Read(name))
    await registry.register_skill(ToolSearchSkill(registry))
    # The cue names the tools the embedder would pick.
    monkeypatch.setattr(registry, "_semantic_reads",
                        lambda cues, candidates, limit=None: [c["name"] for c in candidates if c["name"] in cues])
    return registry


def _turn(session_id=7, **values):
    return SimpleNamespace(**{**dict(user_id=1, session_id=session_id, agent_id="speda", triggered_by="user",
        task_role="interactive", parent_step_id=None, allowed_tools=None, effective_policy=None, extra={}), **values})


def _names(registry, context):
    return [tool["name"] for tool in registry.list_tools(context)]


async def test_follow_up_keeps_the_same_tools_and_names_new_ones(registry):
    first, second = _turn(), _turn()
    registry.preload_reads(first, "zeta_read")
    registry.preload_reads(second, "alpha_read")
    assert _names(registry, second) == _names(registry, first) == ["tool_search", "zeta_read"]
    assert second.extra["suggested_tools"] == ["alpha_read"] and "suggested_tools" not in first.extra


async def test_a_searched_tool_joins_the_end_and_stays(registry):
    turn = _turn()
    registry.preload_reads(turn, "zeta_read")
    before = registry.list_tools(turn)
    await ToolSearchSkill(registry).execute({"query": "alpha_read"}, turn)
    assert registry.list_tools(turn)[:len(before)] == before and _names(registry, turn)[-1] == "alpha_read"
    later = _turn()
    registry.preload_reads(later, "")
    assert registry.list_tools(later) == registry.list_tools(turn)


async def test_kept_tools_never_cross_chats_or_widen_authority(registry):
    registry.preload_reads(_turn(), "zeta_read alpha_read")
    for other in (_turn(8), _turn(user_id=2), _turn(agent_id="friday"), _turn(triggered_by="n8n")):
        registry.preload_reads(other, "")
        assert _names(registry, other) == ["tool_search"]
    narrowed = _turn(allowed_tools={"tool_search", "alpha_read"})
    registry.preload_reads(narrowed, "")
    assert _names(registry, narrowed) == ["tool_search", "alpha_read"]


async def test_remembered_chats_are_bounded(registry, monkeypatch):
    monkeypatch.setattr(registry, "CHATS_REMEMBERED", 2)
    for session in (1, 2, 3):
        registry.preload_reads(_turn(session), "zeta_read")
    assert [key[1] for key in registry._chat_tools] == [2, 3]
