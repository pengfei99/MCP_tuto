"""Serveur MCP construit avec FastMCP.

Expose des exemples de chaque primitive MCP : outils (tools),
ressources (resources) et invites (prompts).
"""

from datetime import datetime, timezone

from fastmcp import FastMCP

mcp = FastMCP(
    name="mcp-server",
    instructions="Serveur MCP d'exemple : outils de calcul, ressources et invites.",
)


# --- Outils -----------------------------------------------------------------


@mcp.tool
def add(a: float, b: float) -> float:
    """Additionne deux nombres."""
    return a + b


@mcp.tool
def multiply(a: float, b: float) -> float:
    """Multiplie deux nombres."""
    return a * b


@mcp.tool
def current_time() -> str:
    """Renvoie la date et l'heure actuelles (UTC, format ISO 8601)."""
    return datetime.now(timezone.utc).isoformat()


# --- Ressources -------------------------------------------------------------


@mcp.resource("config://version")
def version() -> str:
    """Version du serveur."""
    return "0.1.0"


@mcp.resource("greeting://{name}")
def greeting(name: str) -> str:
    """Message de bienvenue personnalisé (ressource paramétrée)."""
    return f"Bonjour, {name} !"


# --- Invites ----------------------------------------------------------------


@mcp.prompt
def summarize(text: str) -> str:
    """Invite demandant un résumé concis du texte fourni."""
    return f"Résume le texte suivant en trois phrases maximum :\n\n{text}"


if __name__ == "__main__":
    mcp.run()
