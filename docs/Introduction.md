# MCP

In this document, we will introduce `Model Context Protocol (MCP)`. It contains the below sections:

1. What is MCP?
2. Why MCP?
3. General Architecture
4. Protocol Primitives
5. Transports and Lifecycle
6. Security
7. Common Implementations
8. Sources
9. Appendix: FastMCP Server Example

---

## 1. What is MCP?

The **Model Context Protocol (MCP)** is an open protocol that standardizes how an application using a large language model (LLM) connects to external data sources and tools.

- **Origin:** Published by Anthropic in November 2024 as an open-source specification and set of software development kits (SDKs).
- **Governance:** In December 2025, Anthropic donated MCP to the **Agentic AI Foundation (AAIF)**, a directed fund under the Linux Foundation co-founded alongside Block and OpenAI to steward open standards for agentic AI.
- **Core Principle:** MCP plays a role for AI applications comparable to that of the `Language Server Protocol (LSP)` for code editors: a shared, standardized protocol connecting many clients to many servers.
- **Technical Foundation:** JSON-RPC 2.0 messages exchanged over a local transport (`stdio`) or a network transport (`Streamable HTTP`).

An MCP server exposes **capabilities** (`tools, resources, prompts`); any MCP-compatible application (such as Claude Desktop, Claude Code, an IDE, or an internal agent) 
can dynamically discover and use them without custom per-integration code.

---

## 2. Why MCP?

### 2.1 The Problem: $M \times N$ Integration

Without a common protocol, each AI application must develop and maintain a custom connector for every external system 
(databases, messaging platforms, document management systems, business APIs). For $M$ applications and $N$ systems, organizations face up to $M \times N$ 
bespoke integrations, each with its own data format, authentication flow, and maintenance overhead.

![mcp_m_to_n.webp](../imgs/mcp_m_to_n.webp)

### 2.2 MCP's Answer: $M + N$

With MCP, each host application implements the MCP client role once, and each system is exposed once through an MCP server. 
The integration complexity drops from $M \times N$ to $M + N$.

![mcp_m_plus_n.webp](../imgs/mcp_m_plus_n.webp)

### 2.3 Expected Benefits

| Benefit                | Description                                                                                                                                |
|------------------------|--------------------------------------------------------------------------------------------------------------------------------------------|
| Interoperability       | A single server can be reused across multiple applications (MCP client compatible IDEs, custom internal agents).                           |
| Dynamic discovery      | The client queries the server at runtime to inspect available tools and their JSON input schemas, avoiding hardcoded function definitions. |
| Separation of concerns | The model does not hold direct credentials; the server encapsulates business logic and access controls.                                    |
| User control           | The host application can require explicit human approval before executing sensitive tool calls.                                            |
| Reusability            | Growing ecosystem of ready-to-use servers (file systems, Git, browsers, SaaS tools).                                                       |
| Vendor independence    | Open protocol not tied to a single model provider.                                                                                         |

### 2.4 What MCP is Not

- It is **not** an AI model or a hosted cloud service.
- It is **not** a complete security boundary on its own: it transports structured requests, while actual security depends on host, transport, and server implementation (see Section 6).
- It is **not** a replacement for existing APIs: an MCP server typically wraps or builds upon existing APIs, databases, or internal services.

---

## 3. General Architecture

### 3.1 The Three Roles

| Role   | Definition                                                                                                                      | Examples                                                        |
|--------|---------------------------------------------------------------------------------------------------------------------------------|-----------------------------------------------------------------|
| Host   | The user-facing application that integrates the LLM, manages user consent/permissions, and coordinates one or more MCP clients. | Claude Desktop/Code, Open Code, VS Code, Hermes agent, etc.     |
| Client | A protocol component instantiated by the host that maintains a 1:1 stateful connection with **one** MCP server.                 | Built-in MCP client module inside the host, `fastmcp.Client`    |
| Server | A program that exposes capabilities (tools, resources, prompts) to clients via the MCP protocol.                                | File system server, GitHub server, internal business API server |

### 3.2 Architecture Diagram

```
+--------------------------------------------------+
|  HOST (e.g., Claude Desktop)                     |
|                                                  |
|   +---------+     +----------+   +----------+    |
|   |   LLM   | <-> | Client 1 |   | Client 2 |    |
|   +---------+     +----+-----+   +----+-----+    |
+------------------------|--------------|----------+
                         |              |
              stdio (local)      HTTP (remote)
                         |              |
                 +-------v------+  +----v---------------+
                 | Local MCP    |  | Remote MCP         |
                 | Server       |  | Server             |
                 | (files)      |  | (business API)     |
                 +-------+------+  +----+---------------+
                         |              |
                   Local file       Database, API,
                   system           or SaaS service
```

### 3.3 Execution Flow of a Tool Call

1. The host starts or connects to the server; the client and server negotiate protocol versions and capabilities (`initialize`).
2. The client retrieves the list of available tools (`tools/list`), including their descriptions and JSON input schemas.
3. The host passes those tool definitions to the LLM alongside the user's prompt.
4. The LLM decides to invoke a tool and generates structured arguments matching the schema.
5. The host prompts the user for approval, if required by policy or user settings.
6. The client sends a `tools/call` request to the server, which executes the action and returns the result.
7. The result is injected back into the LLM's context so the model can formulate its final response.

The LLM never communicates directly with the MCP server: all interactions are mediated by the host and its MCP client.

---

## 4. Protocol Primitives

### 4.1 Server-Exposed Primitives

| Primitive          | Controlled by | Role | Example |
|--------------------|---------------|------|---------|
| Tools              | Model         | Executable functions that perform computations or side effects, described by a JSON Schema. | `add(a, b)`, `create_ticket(title)` |
| Resources          | Application   | Read-only data identified by a URI and provided to the model or user as context. | `config://version`, `file:///report.txt` |
| Resource Templates | Application   | Parameterized resources defined via RFC 6570 URI templates. | `greeting://{name}` |
| Prompts            | User          | Reusable message templates or workflows, often surfaced as slash commands or menu items. | `summarize(text)` |

### 4.2 Client-Exposed Primitives

| Primitive   | Role |
|-------------|------|
| Sampling    | Allows a server to request an LLM completion through the host/client without needing its own direct LLM API keys (subject to host approval). |
| Roots       | Allows the client to declare the filesystem or URI boundaries within which the server is permitted to operate. |
| Elicitation | Allows a server to request additional structured input from the user mid-execution. |

### 4.3 Cross-Cutting Utilities

List-change notifications (`tools/list_changed`, `resources/list_changed`, `prompts/list_changed`), progress tracking, request cancellation, structured logging, cursor-based pagination, and argument auto-completion.

---

## 5. Transports and Lifecycle

### 5.1 Transports

| Transport               | How It Works | Typical Use Case |
|-------------------------|--------------|------------------|
| `stdio`                 | The host launches the server as a local child process; JSON-RPC messages are exchanged over `stdin` and `stdout`. | Local servers, developer tools, local file access. |
| Streamable HTTP         | The server exposes a single HTTP endpoint (e.g., `/mcp`); clients send HTTP `POST` requests and receive JSON responses or Server-Sent Events (SSE) streams. Sessions are tracked via the `Mcp-Session-Id` header. | Remote, multi-user, or shared network servers. |
| HTTP + SSE (deprecated) | Legacy transport from the initial specification, superseded by Streamable HTTP. | Avoid for new implementations; retained only for backward compatibility. |

### 5.2 Session Lifecycle

1. **Initialization:** The client sends an `initialize` request (protocol version, client capabilities, implementation info); 
    the server responds with its capabilities; the client confirms readiness with the `notifications/initialized` notification.
2. **Operation:** Bidirectional exchange of requests (`tools/list`, `tools/call`, `resources/read`, `prompts/get`, etc.) and notifications.
3. **Shutdown:** Clean termination of the child process (`stdio`) or closure/expiration of the HTTP session.

### 5.3 Specification Versions

The MCP specification uses date-based versioning (notably `2024-11-05`, `2025-03-26`, `2025-06-18`, `2025-11-25`, and subsequent `2026` releases). Successive revisions introduced Streamable HTTP, the OAuth 2.1-based HTTP authorization framework, structured tool outputs, and user elicitation. Always verify the active target revision on the official specification site.

---


## 7. Common Implementations

The lists below are indicative rather than exhaustive, as the MCP ecosystem evolves rapidly.

### 7.1 Official SDKs

Maintained under the `modelcontextprotocol` GitHub organization:

| Language      | Repository / Package |
|---------------|----------------------|
| Python        | `modelcontextprotocol/python-sdk` (`mcp` package) |
| TypeScript    | `modelcontextprotocol/typescript-sdk` (`@modelcontextprotocol/sdk`) |
| Java, Kotlin  | `java-sdk`, `kotlin-sdk` |
| C# / .NET     | `csharp-sdk` (maintained in collaboration with Microsoft) |
| Go            | `go-sdk` (maintained in collaboration with Google) |
| Others        | Ruby, Rust, Swift, PHP |

### 7.2 Frameworks

| Framework | Language | Key Features |
|-----------|----------|--------------|
| FastMCP   | Python   | Decorators (`@mcp.tool`, `@mcp.resource`, `@mcp.prompt`), built-in client, proxy/composition, authentication integrations (JWT, OAuth, Keycloak, Entra ID), and CLI tooling. FastMCP 1.0 was integrated into the official Python SDK (`mcp.server.fastmcp`), while standalone FastMCP (`fastmcp`) continues to evolve independently with advanced features. |
| Spring AI | Java     | Native MCP client and server abstractions integrated into the Spring ecosystem. |
| Others    | Various  | Built-in MCP adapters in agent frameworks such as LangChain, LlamaIndex, and the OpenAI Agents SDK. |

### 7.3 Host Applications (Clients)

| Category             | Examples |
|----------------------|----------|
| AI Assistants        | Claude Desktop, claude.ai (remote connectors), ChatGPT (connectors) |
| Developer Tools      | Claude Code, Visual Studio Code (GitHub Copilot), Cursor, Windsurf, Zed, JetBrains IDEs, Gemini CLI |
| Enterprise Platforms | Microsoft Copilot Studio, major cloud provider agent platforms |

### 7.4 Servers

| Category             | Examples |
|----------------------|----------|
| Reference Servers    | `filesystem`, `git`, `fetch`, `memory`, `time`, `everything` (test server) in `modelcontextprotocol/servers` |
| Development          | GitHub MCP Server, Playwright MCP (browser automation), Sentry |
| Collaboration Tools  | Atlassian (Jira, Confluence), Notion, Slack, Google Workspace |
| Data & Storage       | Connectors for PostgreSQL, SQLite, and enterprise data warehouses |
| Discovery            | Official MCP Registry for discovering vetted public servers |

Before adopting any third-party MCP server, verify its publisher, source code, requested permissions, and maintenance status.

---

## 8. Sources

| Source                                              | URL |
|-----------------------------------------------------|-----|
| Official MCP website and documentation              | https://modelcontextprotocol.io |
| MCP Specification                                   | https://modelcontextprotocol.io/specification |
| GitHub Organization (SDKs and reference servers)    | https://github.com/modelcontextprotocol |
| Initial Anthropic announcement (November 2024)      | https://www.anthropic.com/news/model-context-protocol |
| Linux Foundation AAIF announcement (December 2025)  | https://www.linuxfoundation.org/press/linux-foundation-announces-the-formation-of-the-agentic-ai-foundation |
| FastMCP Documentation                               | https://gofastmcp.com |
| JSON-RPC 2.0 Specification                          | https://www.jsonrpc.org/specification |

---

## 9. Appendix: FastMCP Server Example

Below is a minimal Python example illustrating how an internal read-only MCP server can be structured using **FastMCP** (`fastmcp` package), exposing one **tool**, one **resource**, and one **prompt**.

```python
from fastmcp import FastMCP

# Initialize the MCP server with a clear service name
mcp = FastMCP(name="CASD-Metadata-Helper")


@mcp.tool
def search_public_catalog(keyword: str, max_results: int = 5) -> list[dict]:
    """
    Search non-confidential public dataset metadata by keyword.
    Only returns approved public catalog entries.
    """
    catalog = [
        {"id": "DS-001", "title": "Annual Labor Force Survey (Metadata)", "domain": "Employment"},
        {"id": "DS-002", "title": "Enterprise Innovation Survey (Metadata)", "domain": "Economy"},
    ]
    matches = [
        item for item in catalog
        if keyword.lower() in item["title"].lower() or keyword.lower() in item["domain"].lower()
    ]
    return matches[:max_results]


@mcp.resource("config://service-policy")
def get_service_policy() -> str:
    """Expose usage rules as a read-only resource for the host/client."""
    return (
        "This server provides public metadata only. "
        "No individual-level or confidential statistical data is accessible."
    )


@mcp.prompt
def summarize_dataset_request(topic: str) -> str:
    """Reusable prompt template guiding the model to query public metadata safely."""
    return (
        f"Use the 'search_public_catalog' tool to find public datasets related to '{topic}', "
        "then summarize their scope without inferring restricted variables."
    )


if __name__ == "__main__":
    # Runs over stdio by default for local host integration;
    # use mcp.run(transport="http", host="127.0.0.1", port=8000) for remote deployment.
    mcp.run()
```

### Running and Testing Locally

- **Local execution (`stdio`):** Configure the host (e.g., Claude Desktop or VS Code) to launch `python server.py`.
- **Interactive inspection:** Use the FastMCP or official MCP Inspector CLI (`fastmcp dev server.py` or `mcp dev server.py`) to test tools, resources, and schemas before integrating with an LLM host.