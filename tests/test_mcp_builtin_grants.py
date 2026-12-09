"""Built-in retrieval servers must declare read-only tools (Rule 9) and survive cold npx starts."""
from app.mcp.servers import (NOTION_READ_ONLY_TOOLS, STDIO_COLD_START_TIMEOUT, TAVILY_READ_ONLY_TOOLS,
                             build_notion_client)


class _Token:
    async def get(self):
        return 'fixture-token'


def test_notion_reads_are_read_only_and_writes_are_not():
    client = build_notion_client(_Token())
    assert client.read_only('API-post-search') and client.read_only('API-retrieve-page-markdown')
    assert not client.read_only('API-post-page') and not client.read_only('API-delete-a-block')
    assert client.connect_timeout >= STDIO_COLD_START_TIMEOUT


def test_notion_grants_survive_reconnect():
    from app.services.connections import clone_connection
    client = build_notion_client(_Token())
    assert clone_connection(client).read_only_tools == NOTION_READ_ONLY_TOOLS


def test_tavily_tools_are_all_read_only():
    assert {'tavily_search', 'tavily_extract'} <= TAVILY_READ_ONLY_TOOLS
