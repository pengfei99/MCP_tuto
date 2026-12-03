"""Point d'entrée du serveur MCP."""

import argparse

from mcp_server.server import mcp

__all__ = ["mcp", "main"]


def main() -> None:
    parser = argparse.ArgumentParser(description="Lance le serveur MCP.")
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="Transport MCP (défaut : stdio).",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Hôte pour le transport http.")
    parser.add_argument("--port", type=int, default=8000, help="Port pour le transport http.")
    args = parser.parse_args()

    if args.transport == "http":
        mcp.run(transport="http", host=args.host, port=args.port)
    else:
        mcp.run()
