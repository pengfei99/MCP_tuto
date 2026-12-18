"""
To make this agent works, you need to create a file src/creds/om_tokens.py:

url = "http://datacatalog.casd.local/mcp"
token = "om token"
model_path = "/path/to/qwen2.5-7b-instruct-q4_k_m.gguf"

uv run src/mcp_client/om_agent.py
"""
from __future__ import annotations

import argparse
import asyncio
import json
import operator
import os
import sys
from typing import Annotated, Any, TypedDict

from fastmcp import Client
from fastmcp.client.transports import StreamableHttpTransport
from creds.om_tokens import token, url, model_path
from langgraph.graph import END, START, StateGraph

EXIT_OK, EXIT_CONFIG, EXIT_CONNECTION, EXIT_INTERRUPTED = 0, 1, 2, 130

# Outils exclus par défaut (modification du catalogue). Liste à ajuster
# selon les noms réellement exposés par votre version d'OpenMetadata.
WRITE_PREFIXES = ("create_", "patch_", "update_", "delete_", "add_", "remove_", "set_")
MAX_OBSERVATION_CHARS = 6000
DESC_MAX_LEN = 200

SYSTEM_PROMPT = """Vous êtes un assistant qui répond aux questions sur le catalogue \
de métadonnées OpenMetadata. Vous disposez des outils suivants :
{tools}

À chaque tour, répondez uniquement par un objet JSON contenant :
- "thought" : raisonnement bref (une ou deux phrases) ;
- "action" : "call_tool" pour appeler un outil, "final_answer" pour conclure ;
- "tool_name" : nom de l'outil (ignoré si action = "final_answer") ;
- "arguments" : objet des paramètres de l'outil ({{}} si action = "final_answer") ;
- "answer" : réponse finale en français ("" si action = "call_tool").

Règles : appuyez-vous uniquement sur les résultats des outils, n'inventez aucun nom \
de table, de colonne ou de propriétaire. Si l'information est introuvable, dites-le. \
Ne répétez pas un appel identique à un appel précédent."""


class ConfigError(Exception):
    pass


class AgentState(TypedDict):
    messages: Annotated[list[dict], operator.add]  # historique, en ajout seul
    steps: int
    pending: dict | None  # appel d'outil en attente
    final: str | None  # réponse finale


# --------------------------------------------------------------------------- utilitaires

def short(text: str | None, max_len: int = DESC_MAX_LEN) -> str:
    if not text:
        return ""
    line = " ".join(text.split())
    return line if len(line) <= max_len else line[: max_len - 3] + "..."


def truncate(text: str, max_chars: int = MAX_OBSERVATION_CHARS) -> str:
    if len(text) <= max_chars:
        return text
    return text[:max_chars] + f"\n[... résultat tronqué : {len(text) - max_chars} caractères omis]"


def describe_tools(tools: list[Any]) -> str:
    lines = []
    for tool in tools:
        schema = tool.inputSchema or {}
        props = schema.get("properties", {}) or {}
        required = set(schema.get("required", []) or [])
        params = ", ".join(
            f"{name}: {spec.get('type', 'any')}{' (requis)' if name in required else ''}"
            for name, spec in props.items()
        )
        lines.append(f"- {tool.name}({params}) : {short(tool.description)}")
    return "\n".join(lines)


def decision_schema(tool_names: list[str]) -> dict:
    """Schéma JSON imposé au modèle via la grammaire llama.cpp."""
    return {
        "type": "object",
        "properties": {
            "thought": {"type": "string"},
            "action": {"type": "string", "enum": ["call_tool", "final_answer"]},
            "tool_name": {"type": "string", "enum": tool_names},
            "arguments": {"type": "object"},
            "answer": {"type": "string"},
        },
        "required": ["thought", "action", "tool_name", "arguments", "answer"],
    }


def render_result(result: Any) -> str:
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return json.dumps(structured, ensure_ascii=False, default=str)
    parts = []
    for block in result.content:
        text = getattr(block, "text", None)
        parts.append(text if text is not None else f"[bloc {getattr(block, 'type', '?')}]")
    return "\n".join(parts)


def log(verbose: bool, message: str) -> None:
    if verbose:
        print(message, file=sys.stderr)


# --------------------------------------------------------------------------- graphe

def build_graph(llm: Any, mcp: Any, tools: dict[str, Any], max_steps: int,
                temperature: float, verbose: bool):
    schema = decision_schema(list(tools))

    async def agent_node(state: AgentState) -> dict:
        steps = state["steps"] + 1
        try:
            response = await asyncio.to_thread(
                llm.create_chat_completion,
                messages=state["messages"],
                response_format={"type": "json_object", "schema": schema},
                temperature=temperature,
                max_tokens=1024,
            )
        except Exception as exc:  # contexte dépassé, erreur du modèle...
            return {"messages": [], "steps": steps, "pending": None,
                    "final": f"Erreur du modèle : {type(exc).__name__}: {exc}"}

        raw = response["choices"][0]["message"]["content"] or ""
        assistant_msg = {"role": "assistant", "content": raw}
        try:
            decision = json.loads(raw)
        except json.JSONDecodeError:
            log(verbose, f"[étape {steps}] sortie non JSON, nouvelle tentative")
            retry = {"role": "user", "content": "Votre réponse n'était pas un JSON valide. "
                                                "Répondez uniquement par l'objet JSON demandé."}
            return {"messages": [assistant_msg, retry], "steps": steps,
                    "pending": None, "final": None}

        log(verbose, f"[étape {steps}] {short(decision.get('thought'), 300)}")
        if decision.get("action") == "final_answer":
            return {"messages": [assistant_msg], "steps": steps, "pending": None,
                    "final": decision.get("answer") or "(réponse vide)"}

        call = {"name": decision.get("tool_name"), "arguments": decision.get("arguments") or {}}
        log(verbose, f"[étape {steps}] appel {call['name']} {json.dumps(call['arguments'], ensure_ascii=False)}")
        return {"messages": [assistant_msg], "steps": steps, "pending": call, "final": None}

    async def tool_node(state: AgentState) -> dict:
        call = state["pending"] or {}
        name, arguments = call.get("name"), call.get("arguments", {})
        tool = tools.get(name)

        if tool is None:
            observation = f"Erreur : outil inconnu ou non autorisé : {name}"
        else:
            required = (tool.inputSchema or {}).get("required", []) or []
            missing = [r for r in required if r not in arguments]
            if missing:
                observation = f"Erreur : paramètre(s) requis manquant(s) : {', '.join(missing)}"
            else:
                try:
                    result = await mcp.call_tool(name, arguments, raise_on_error=False)
                    observation = render_result(result)
                    if result.is_error:
                        observation = f"Erreur renvoyée par l'outil : {observation}"
                except Exception as exc:
                    observation = f"Erreur lors de l'appel : {type(exc).__name__}: {exc}"

        log(verbose, f"           -> {short(observation, 300)}")
        message = {"role": "user", "content": f"Résultat de l'outil {name} :\n{truncate(observation)}"}
        return {"messages": [message], "pending": None}

    def route(state: AgentState) -> str:
        if state.get("final") is not None or state["steps"] >= max_steps:
            return END
        return "tools" if state.get("pending") else "agent"

    graph = StateGraph(AgentState)
    graph.add_node("agent", agent_node)
    graph.add_node("tools", tool_node)
    graph.add_edge(START, "agent")
    graph.add_conditional_edges("agent", route, {"tools": "tools", "agent": "agent", END: END})
    graph.add_edge("tools", "agent")
    return graph.compile()


async def ask(graph: Any, system_prompt: str, question: str, max_steps: int) -> str:
    initial: AgentState = {
        "messages": [{"role": "system", "content": system_prompt},
                     {"role": "user", "content": question}],
        "steps": 0, "pending": None, "final": None,
    }
    state = await graph.ainvoke(initial, config={"recursion_limit": 2 * max_steps + 5})
    return state.get("final") or (
        f"Aucune réponse finale après {max_steps} étapes. "
        "Reformulez la question ou augmentez --max-steps.")


# --------------------------------------------------------------------------- exécution

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Agent local interrogeant le serveur MCP d'OpenMetadata.")
    p.add_argument("question", nargs="?", help="Question (mode interactif si absente).")
    p.add_argument("--model", default=os.environ.get("LLAMA_MODEL_PATH"), help="Chemin du modèle GGUF.")
    p.add_argument("--n-ctx", type=int, default=8192, help="Taille du contexte (défaut : 8192).")
    p.add_argument("--n-gpu-layers", type=int, default=0, help="Couches sur GPU (-1 = toutes).")
    p.add_argument("--chat-format", default=None,
                   help="Format de chat llama.cpp (défaut : modèle intégré au GGUF).")
    p.add_argument("--temperature", type=float, default=0.1)
    p.add_argument("--max-steps", type=int, default=8, help="Nombre maximal de tours (défaut : 8).")
    p.add_argument("--timeout", type=float, default=60.0, help="Délai MCP en secondes.")
    p.add_argument("--allow-write", action="store_true",
                   help="Autorise les outils de modification du catalogue (déconseillé).")
    p.add_argument("--verbose", "-v", action="store_true", help="Affiche le raisonnement et les appels.")
    return p.parse_args()


def load_config(args: argparse.Namespace) -> tuple[str, str]:

    missing = [n for n, v in (("OPENMETADATA_MCP_URL", url), ("OPENMETADATA_TOKEN", token)) if not v]
    if missing:
        raise ConfigError(f"Variable(s) d'environnement manquante(s) : {', '.join(missing)}")
    if url.startswith("http://"):
        print("AVERTISSEMENT : connexion non chiffrée (http).", file=sys.stderr)
    return url, token


async def run(args: argparse.Namespace, url: str, token: str) -> int:
    from llama_cpp import Llama  # import différé : chargement lourd

    print("Chargement du modèle...", file=sys.stderr)
    try:
        llm = Llama(model_path=model_path, n_ctx=args.n_ctx, n_gpu_layers=args.n_gpu_layers,
                    chat_format=args.chat_format, verbose=False)
    except Exception as exc:
        raise ConfigError(f"Impossible de charger le modèle : {exc}") from exc

    transport = StreamableHttpTransport(url=url, headers={"Authorization": f"Bearer {token}"})
    try:
        async with Client(transport, timeout=args.timeout) as mcp:
            all_tools = await mcp.list_tools()
            allowed = [t for t in all_tools
                       if args.allow_write or not t.name.startswith(WRITE_PREFIXES)]
            excluded = sorted({t.name for t in all_tools} - {t.name for t in allowed})
            if excluded:
                print(f"Outils exclus (écriture) : {', '.join(excluded)}", file=sys.stderr)
            if not allowed:
                raise ConfigError("Aucun outil disponible après filtrage.")

            tools = {t.name: t for t in allowed}
            graph = build_graph(llm, mcp, tools, args.max_steps, args.temperature, args.verbose)
            system_prompt = SYSTEM_PROMPT.format(tools=describe_tools(allowed))
            print(f"Connecté. {len(tools)} outil(s) disponible(s).", file=sys.stderr)

            if args.question:
                print(await ask(graph, system_prompt, args.question, args.max_steps))
                return EXIT_OK

            print("Mode interactif. Saisissez une question, ou 'quit' pour quitter.")
            while True:
                question = (await asyncio.to_thread(input, "\n> ")).strip()
                if question.lower() in {"quit", "exit", "q"}:
                    return EXIT_OK
                if question:
                    print(await ask(graph, system_prompt, question, args.max_steps))
    except (ConfigError, KeyboardInterrupt, EOFError):
        raise
    except Exception as exc:
        print(f"ERREUR : connexion MCP impossible ({url}) : {type(exc).__name__}: {exc}",
              file=sys.stderr)
        return EXIT_CONNECTION


def main() -> int:
    args = parse_args()
    try:
        url, token = load_config(args)
        return asyncio.run(run(args, url, token))
    except ConfigError as exc:
        print(f"ERREUR : {exc}", file=sys.stderr)
        return EXIT_CONFIG
    except (KeyboardInterrupt, EOFError):
        print("\nInterrompu.", file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())