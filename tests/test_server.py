import pytest
from fastmcp import Client

from mcp_server.server import mcp


@pytest.fixture
async def client():
    async with Client(mcp) as c:
        yield c


async def test_list_tools(client):
    names = {t.name for t in await client.list_tools()}
    assert {"add", "multiply", "current_time"} <= names


async def test_add(client):
    result = await client.call_tool("add", {"a": 2, "b": 3})
    assert result.data == 5


async def test_multiply(client):
    result = await client.call_tool("multiply", {"a": 4, "b": 2.5})
    assert result.data == 10


async def test_resource_template(client):
    contents = await client.read_resource("greeting://Alice")
    assert contents[0].text == "Bonjour, Alice !"


async def test_prompt(client):
    result = await client.get_prompt("summarize", {"text": "abc"})
    assert "abc" in result.messages[0].content.text
