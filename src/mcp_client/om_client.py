"""
uv run src/mcp_client/om_client.py

"""
from __future__ import annotations

import argparse
import asyncio
import json
from creds.om_tokens import token, url
import sys
from typing import Any

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport

EXIT_OK = 0
EXIT_CONFIG = 1
EXIT_CONNECTION = 2
EXIT_TOOL = 3
EXIT_INTERRUPTED = 130

SEARCH_TOOL = "search_metadata"
DESC_MAX_LEN = 100


class CheckFailed(Exception):
    """Échec contrôlé du test, associé à un code de sortie."""

    def __init__(self, message: str, code: int) -> None:
        super().__init__(message)
        self.code = code


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Teste le serveur MCP d'OpenMetadata (outils, prompts, recherche)."
    )
    parser.add_argument("--query", default="dim_customer",
                        help="Terme recherché avec search_metadata (défaut : dim_customer).")
    parser.add_argument("--size", type=int, default=5,
                        help="Nombre maximal de résultats (défaut : 5).")
    parser.add_argument("--timeout", type=float, default=30.0,
                        help="Délai d'attente des requêtes MCP, en secondes (défaut : 30).")
    parser.add_argument("--show-schema", action="store_true",
                        help="Affiche le schéma d'entrée de search_metadata.")
    return parser.parse_args()


def load_config() -> tuple[str, str]:
    """Lit et valide la configuration ; échoue immédiatement si elle est incomplète."""

    missing = [name for name, value in
               (("OPENMETADATA_MCP_URL", url), ("OPENMETADATA_TOKEN", token)) if not value]
    if missing:
        raise CheckFailed(f"Variable(s) d'environnement manquante(s) : {', '.join(missing)}",
                          EXIT_CONFIG)
    if not url.startswith(("https://", "http://")):
        raise CheckFailed(f"URL invalide : {url}", EXIT_CONFIG)
    if url.startswith("http://"):
        print("AVERTISSEMENT : connexion non chiffrée (http). Le jeton transite en clair.",
              file=sys.stderr)
    return url, token


def short(text: str | None) -> str:
    """Première ligne d'une description, tronquée."""
    if not text:
        return ""
    first_line = text.strip().splitlines()[0]
    if len(first_line) > DESC_MAX_LEN:
        return first_line[: DESC_MAX_LEN - 3] + "..."
    return first_line


def format_text(text: str) -> str:
    """Met en forme un texte JSON ; renvoie le texte brut sinon."""
    try:
        return json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except (TypeError, ValueError):
        return text


def print_content(content: list[Any], stream=sys.stdout) -> None:
    """Affiche les blocs de contenu MCP (texte en priorité)."""
    for block in content:
        text = getattr(block, "text", None)
        if text is not None:
            print(format_text(text), file=stream)
        else:
            print(f"[bloc {getattr(block, 'type', type(block).__name__)}]", file=stream)


async def check_prompts(client: Client) -> None:
    """Liste les prompts si le serveur déclare cette capacité ; non bloquant."""
    init = getattr(client, "initialize_result", None)
    caps = getattr(init, "capabilities", None)
    if caps is not None and getattr(caps, "prompts", None) is None:
        print("\nLe serveur ne déclare pas de prompts.")
        return
    try:
        prompts = await client.list_prompts()
    except Exception as exc:  # capacité absente ou non implémentée
        print(f"\nPrompts non disponibles : {type(exc).__name__}: {exc}", file=sys.stderr)
        return
    print(f"\n{len(prompts)} prompt(s) :")
    for prompt in prompts:
        print(f"  - {prompt.name}")


def build_search_args(tool: Any, query: str, size: int) -> dict[str, Any]:
    """Construit les arguments d'après le schéma réellement exposé par l'outil."""
    schema = getattr(tool, "inputSchema", None) or {}
    props = schema.get("properties", {}) or {}

    if props and "query" not in props:
        raise CheckFailed(
            f"Schéma inattendu pour {SEARCH_TOOL} : paramètre 'query' absent. "
            f"Paramètres exposés : {', '.join(props)}",
            EXIT_TOOL,
        )
    args: dict[str, Any] = {"query": query}
    if not props:
        args["size"] = size
    else:
        for name in ("size", "limit"):
            if name in props:
                args[name] = size
                break
    return args


async def run(args: argparse.Namespace, url: str, token: str) -> int:
    # Seul l'en-tête d'authentification est fourni : Content-Type et Accept
    # sont gérés par le transport selon le type de requête (POST, GET, DELETE).
    transport = StreamableHttpTransport(url=url, headers={"Authorization": f"Bearer {token}"})

    try:
        async with Client(transport, timeout=args.timeout) as client:
            tools = await client.list_tools()
            print(f"Connecté à {url}. {len(tools)} outil(s) :")
            for tool in tools:
                print(f"  - {tool.name}: {short(tool.description)}")

            await check_prompts(client)

            tools_by_name = {tool.name: tool for tool in tools}
            search_tool = tools_by_name.get(SEARCH_TOOL)
            if search_tool is None:
                raise CheckFailed(f"Outil {SEARCH_TOOL} absent du serveur.", EXIT_TOOL)

            if args.show_schema:
                print(f"\nSchéma d'entrée de {SEARCH_TOOL} :")
                print(json.dumps(search_tool.inputSchema, indent=2, ensure_ascii=False))

            call_args = build_search_args(search_tool, args.query, args.size)
            print(f"\nAppel de {SEARCH_TOOL} avec {call_args}")
            result = await client.call_tool(SEARCH_TOOL, call_args, raise_on_error=False)

            if result.is_error:
                print(f"L'outil {SEARCH_TOOL} a renvoyé une erreur :", file=sys.stderr)
                print_content(result.content, stream=sys.stderr)
                raise CheckFailed(f"Échec de l'appel à {SEARCH_TOOL}.", EXIT_TOOL)

            print("Résultat :")
            structured = getattr(result, "structured_content", None)
            if structured is not None:
                print(json.dumps(structured, indent=2, ensure_ascii=False, default=str))
            else:
                print_content(result.content)

    except CheckFailed:
        raise
    except Exception as exc:
        # Erreurs réseau, HTTP (401/403/404), délai dépassé ou erreur de protocole.
        # Le message ne contient pas le jeton (les erreurs httpx n'incluent pas les en-têtes).
        raise CheckFailed(
            f"Échec de connexion ou de protocole avec {url} : {type(exc).__name__}: {exc}",
            EXIT_CONNECTION,
        ) from exc

    print("\nTest terminé avec succès.")
    return EXIT_OK


def main() -> int:
    args = parse_args()
    try:
        url, token = load_config()
        return asyncio.run(run(args, url, token))
    except CheckFailed as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return exc.code
    except KeyboardInterrupt:
        print("\nInterrompu.", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
