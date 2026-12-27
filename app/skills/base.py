from abc import ABC, abstractmethod
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.context import AgentContext


class Skill(ABC):
    """
    Base class for all Tier 1 Python Skills.

    Rules (per CLAUDE.md Rule 11):
    - description must be 3–4 sentences minimum.
    - State: what it does, when to use it, when NOT to use it, what it returns.
    - read_only = True for all research/retrieval skills (enables parallel execution).
    """

    name: str
    description: str
    input_schema: dict
    read_only: bool = False  # Set True for research/retrieval skills (Rule 9)
    # Writes only the agents' own records (memory, open items, their office), never the outside world.
    own_records: bool = False
    # Reaches only the owner, and in runs that outside text can steer only for a rule the owner made.
    owner_rules: bool = False
    deferred: bool = False
    search_keywords: str = ""
    memoize: bool = True
    requires_network: bool = False
    restricted_to: frozenset[str] | None = None

    def offered(self, context: "AgentContext") -> bool:
        """Control discovery only. Execution must handle a spent allowance itself."""
        return True

    async def context_data(self, context: "AgentContext"):
        """Optional bounded local read context; never dispatch a side effect."""
        return None

    def progress_summary(self, args, result, context: "AgentContext"):
        """Optional material observation, derived only from a completed result."""
        return None

    @abstractmethod
    async def execute(self, args: dict, context: "AgentContext") -> str:
        """Execute the skill and return a string result for Claude to reason over."""
        ...

    def to_tool_definition(self) -> dict:
        """Return the Anthropic tool definition dict for this skill."""
        defn: dict = {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema,
        }
        return defn
