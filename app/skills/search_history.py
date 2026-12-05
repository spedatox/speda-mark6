"""Archive search alias sharing Iacon's semantic retrieval and lookup budget."""
from app.skills.base import Skill


class SearchHistorySkill(Skill):
    name = 'search_history'
    read_only = True
    deferred = True
    search_keywords = 'history past conversation date archive transcript episode recall'
    description = (
        'Find original messages in this agent\'s conversations by meaning. Supply an owner-local date range when the topic refers to a known date. '
        'Omit the topic to browse original messages within that date range. '
        'When the owner asks about a private chat with another persona, supply its ID in archive_agent. '
        'It shares the same one lookup batch and byte/time allowance as memory_lookup; do not call both for overlapping evidence. '
        'Returns bounded attributed excerpts, original message/source IDs and a cursor. Assistant statements are not owner assertions and partial coverage does not establish absence.')
    input_schema = {'type':'object','properties':{'query':{'type':'string','maxLength':2000},
        'after':{'type':'string','maxLength':10},'before':{'type':'string','maxLength':10},
        'episode':{'type':'boolean','description':'Legacy option. Topic searches rank by semantic relevance.'},
        'limit':{'type':'integer','minimum':1,'maximum':8},'before_message_id':{'type':'integer','minimum':1},
        'archive_agent':{'type':'string','maxLength':64}},
        'additionalProperties':False}

    def __init__(self, lookup): self.lookup=lookup
    def offered(self, context): return self.lookup.offered(context)
    async def execute(self, args, context):
        return await self.lookup.execute({**args, 'query': args.get('query', ''), 'corpus': 'conversation_history'}, context)
