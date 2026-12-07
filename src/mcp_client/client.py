"""Exemple of the MCP client : tool calls, ressources and promptes.

This example requires the MCP server to run via HTTP transport, (stdio will not work).
Server side: uv run mcp-server --transport http --port 8000

Usage :
    uv run python src/mcp_client/client.py                              # serveur HTTP local
    uv run python src/mcp_client/client.py http://127.0.0.1:8000/mcp    # URL explicite
    uv run python mcp_client/client.py src/mcp_server/server.py     # lance le serveur en stdio
"""

import asyncio
import sys
from pathlib import Path

from fastmcp import Client
from fastmcp.exceptions import ToolError


async def main(target: str) -> None:
    # Une URL -> transport HTTP ; un chemin de fichier -> serveur lancé en stdio.
    source = target if "://" in target else Path(target)
    async with Client(source) as client:
        # --- Ressources -----------------------------------------------------
        print("== Ressources ==")
        for r in await client.list_resources():
            print(f"  {r.uri}  -  {r.description}")

        print("== Ressource Template ==")
        for t in await client.list_resource_templates():
            print(f"  {t.uri_template}  -  {t.description}")

        contents = await client.read_resource("config://version")
        print("config://version ->", contents[0].text)

        contents = await client.read_resource("greeting://Alice")
        print("greeting://Alice ->", contents[0].text)

        # --- Invites --------------------------------------------------------
        print("== Promptes ==")
        for p in await client.list_prompts():
            args = ", ".join(a.name for a in (p.arguments or []))
            print(f"  {p.name}({args})  -  {p.description}")

        result = await client.get_prompt("summarize", {"text": "MCP est un protocole ouvert."})
        for message in result.messages:
            print(f"summarize -> [{message.role}] {message.content.text}")

        # --- Outils ---------------------------------------------------------
        await tool_examples(client)


async def tool_examples(client: Client) -> None:
    """Exemples of tool calls """
    # 1. Découvrir les outils et leur schéma d'entrée (JSON Schema)
    print("== Tools ==")
    for tool in await client.list_tools():
        params = ", ".join(tool.input_schema.get("properties", {}))
        print(f"  {tool.name}({params})  -  {tool.description}")

    # 2. Appel simple : result.data contient la valeur Python désérialisée
    result = await client.call_tool("add", {"a": 2, "b": 3})
    print("add(2, 3) ->", result.data)

    # 3. Détail du résultat : contenu texte et contenu structuré (JSON)
    result = await client.call_tool("multiply", {"a": 4, "b": 2.5})
    print("multiply(4, 2.5) ->", result.data)
    print("   contenu texte      :", result.content[0].text)
    print("   contenu structuré  :", result.structured_content)

    # 4. Outil sans argument
    result = await client.call_tool("current_time")
    print("current_time() ->", result.data)

    # 5. Enchaîner des appels : (2 + 3) * 10
    total = (await client.call_tool("add", {"a": 2, "b": 3})).data
    product = (await client.call_tool("multiply", {"a": total, "b": 10})).data
    print("(2 + 3) * 10 ->", product)

    # 6. Appels en parallèle
    results = await asyncio.gather(
        *(client.call_tool("add", {"a": i, "b": i}) for i in range(1, 4))
    )
    print("add(i, i) pour i=1..3 ->", [r.data for r in results])

    # 7. Gestion des erreurs : argument invalide -> ToolError levée par défaut
    try:
        await client.call_tool("add", {"a": "pas un nombre", "b": 1})
    except ToolError as exc:
        print("add('pas un nombre', 1) -> ToolError :", exc)

    # 8. Sans exception : raise_on_error=False, puis tester result.is_error
    result = await client.call_tool("add", {"a": 1}, raise_on_error=False)
    if result.is_error:
        print("add(1) -> erreur :", result.content[0].text)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000/mcp"))
