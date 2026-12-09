import asyncio
from types import SimpleNamespace

from app.services.situation import Situation


class FakeRegistry:
    def __init__(self, allowed, slow=()):
        self.allowed, self.slow, self.calls = allowed, set(slow), []
        self._mcp_original_names = {'mcp_google_calendar_calendar_list_events_ab12': 'calendar_list_events'}

    def list_tools(self, context, include_deferred=False):
        return [{'name': n} for n in self.allowed.get(context.agent_id, [])]

    async def execute(self, name, args, context):
        self.calls.append((context.agent_id, name, args))
        if name in self.slow:
            await asyncio.sleep(10)
        return 'calendar: 09:00 MIS 215 Statistics I' if 'calendar' in name else 'sleep 2026-12-08: 646 min'


def ctx(agent):
    return SimpleNamespace(user_id=1, agent_id=agent, timezone='Europe/Istanbul', request_id='r', extra={})


async def test_snapshot_reads_calendar_and_body_through_authorization_and_caches_per_agent():
    registry = FakeRegistry({'atomix': ['mcp_google_calendar_calendar_list_events_ab12', 'health_data'],
                             'friday': ['health_data']})
    situation = Situation(registry)
    text = await situation.snapshot(ctx('atomix'))
    assert 'MIS 215' in text and '646 min' in text and 'Local time' in text
    calendar_args = next(a for agent, n, a in registry.calls if 'calendar' in n)
    assert calendar_args['time_min'].endswith('Z') and calendar_args['max_results'] == 15
    await situation.snapshot(ctx('atomix'))
    assert len(registry.calls) == 2  # second turn served from cache
    friday = await situation.snapshot(ctx('friday'))
    assert 'MIS 215' not in friday  # an agent never sees a read it is not authorized for, cached or not


async def test_slow_reads_are_left_out_and_nothing_readable_gives_empty(monkeypatch):
    import app.services.situation as module
    monkeypatch.setattr(module, 'READ_SECONDS', 0.05)
    registry = FakeRegistry({'atomix': ['mcp_google_calendar_calendar_list_events_ab12', 'health_data']},
                            slow={'mcp_google_calendar_calendar_list_events_ab12'})
    text = await Situation(registry).snapshot(ctx('atomix'))
    assert '646 min' in text and 'MIS 215' not in text
    assert await Situation(FakeRegistry({})).snapshot(ctx('nobody')) == ''
