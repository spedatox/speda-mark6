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


def test_read_preloading_ranks_by_meaning_not_words(monkeypatch):
    import numpy as np
    import app.services.semantic_index as semantic
    from app.core.registry import CapabilityRegistry

    # Stand-in embedder: the turn shares no word with the health tool, only its meaning.
    meaning = {'Uyku düzeni birazzzz bozuldu': [1, 0, 0]}

    class Embedder:
        def embed_passages_sync(self, texts):
            return np.array([[1, 0, 0] if 'biometrics' in t else [0, 1, 0] if 'weather' in t else [0, 0, 1]
                             for t in texts], dtype=float)

        def embed_query_sync(self, text):
            return np.array(meaning.get(text, [0, 0, 1]), dtype=float)

    monkeypatch.setattr(semantic.NeuralEmbedder, 'shared', classmethod(lambda cls, *a: Embedder()))
    registry = CapabilityRegistry.__new__(CapabilityRegistry)
    registry._mcp_original_names, registry._skills = {}, {}
    registry.PRELOAD_LIMIT = 1
    tools = [{'name': 'health_data', 'description': 'Queries the owner biometrics from the watch.'},
             {'name': 'weather', 'description': 'Current weather forecast.'}]
    assert registry._semantic_reads('Uyku düzeni birazzzz bozuldu', tools) == ['health_data']
    assert registry._semantic_reads('', tools) == []


async def test_live_whereabouts_sit_beside_the_calendar_so_plans_are_weighed_not_assumed():
    class Places:
        async def context_data(self, context):
            return {"owner_location": "At Yurt (dorm) (~12 m from its saved point).",
                    "device_area_label": "Çalışkanlar Mahallesi", "accuracy_m": 9}

    registry = FakeRegistry({'speda': ['mcp_google_calendar_calendar_list_events_ab12', 'known_places']})
    registry._skills = {'known_places': Places()}
    text = await Situation(registry).snapshot(ctx('speda'))
    assert 'At Yurt (dorm)' in text and 'MIS 215' in text
    assert text.index('At Yurt') < text.index('MIS 215')  # where they are, before what was planned
    assert 'not proof of attendance' in text
    unauthorized = FakeRegistry({'friday': ['mcp_google_calendar_calendar_list_events_ab12']})
    unauthorized._skills = {'known_places': Places()}
    assert 'Yurt' not in await Situation(unauthorized).snapshot(ctx('friday'))
