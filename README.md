<div align="center">

# Dipo Code (`dipo-claude-code`)

**High-Performance AI Coding Proxy with Persistent Cross-Session Memory, Universal Prompt Caching & Local LLM Optimization**

*Engineered & Customized by **Mohamed Dipo***

[![License: AGPL v3](https://img.shields.io/badge/License-AGPL_v3-0891b2.svg?style=for-the-badge)](https://github.com/YOUR_GITHUB_USERNAME/dipo-claude-code/blob/main/LICENSE)
[![Python >=3.12](https://img.shields.io/badge/python-%3E%3D3.12-06b6d4.svg?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Testing: Pytest](https://img.shields.io/badge/Testing-Pytest-10b981.svg?style=for-the-badge)](https://github.com/pytest-dev/pytest)
[![Formatter: Ruff](https://img.shields.io/badge/Formatter-ruff-0284c7.svg?style=for-the-badge)](https://github.com/astral-sh/ruff)

[Architectural Upgrades](#architectural-upgrades-by-mohamed-dipo) · [Quick Start](#quick-start) · [Persistent Memory Commands](#persistent-memory-commands) · [Admin Dashboard](#dipo-proxy-control-admin-dashboard) · [Supported Providers](#supported-providers)

</div>

---

## Overview

**Dipo Code** (`dipo-claude-code`) is an enterprise-grade local AI gateway and protocol translator that connects **Claude Code**, **Codex**, **OpenCode**, **Cline**, **Aider**, **VS Code Chat**, **JetBrains ACP**, and **Telegram/Discord** remote coding agents to 60+ cloud, subscription, and local LLM providers through a unified multi-protocol engine (`/v1/messages`, `/v1/chat/completions`, `/v1/responses`, and `/v1beta/models`).

---

## Architectural Upgrades by Mohamed Dipo

### 1. Persistent Cross-Session Memory Layer (`~/.fcc/memory.db`)
Never re-explain your tech stack, coding conventions, or architectural decisions when starting a new Claude Code session:
- **SQLite WAL + FTS5 Hybrid Retrieval:** Stores **Global User Preferences**, **Project-Scoped Memories** (automatically keyed by your working directory / repository path), and **Session Summaries** in `~/.fcc/memory.db` with `bm25` full-text search ranking and content-fingerprint deduplication.
- **Cache-Stable `<long_term_memory>` System Prompt Injection:** At session start, `ModelRouter` retrieves top relevant global and project memories and injects a structured `<long_term_memory>` XML block into the static cached prefix of the `system` prompt. The memory block is pinned per session (`SessionMemoryCache`) so mid-session background updates never mutate the prefix or bust upstream KV/prompt caches.
- **Zero-Latency Background Distillation:** User turns and `/compact` events are inspected asynchronously in the background to extract durable preferences (`"Always use..."`, `"Remember that..."`, `"Architectural decision: ..."`) without adding a single millisecond of latency to streaming responses.
- **Interactive Slash Commands & Visual Memory Manager:** Manage memories directly in chat (`/remember`, `/memories`, `/forget`) or visually from the **Dipo Proxy Control** Admin Dashboard (`http://127.0.0.1:8082/admin/memory`).

### 2. Universal Prompt Caching Translation
Maximizes upstream prompt cache hit rates and cuts token costs and TTFT across OpenAI-compatible and Anthropic-compatible gateways:
- **Structured `cache_control` Preservation:** When `preserve_cache_control=True` (enabled by default for **OpenRouter**, **Alibaba Cloud**, **QwenCloud**, **QwenCloud Coding**, and **Amazon Bedrock**), structured `system`, `user`, and `assistant` content block arrays are preserved rather than flattened into plain strings, forwarding `cache_control: {"type": "ephemeral"}` breakpoints intact.
- **Session Affinity `prompt_cache_key` Injection:** Automatically extracts session affinity headers (`claude-session-id`, `x-claude-code-session-id`, `x-opencode-session`) and injects `prompt_cache_key` into outgoing requests for **OpenAI API**, **Azure OpenAI**, and **OpenRouter**.

### 3. Compact Tool Descriptions & Non-Destructive Tool-Call Repair
Engineered specifically to make local models (**Ollama**, **LM Studio**, **llama.cpp**) and smaller open-weights coding models run reliably with Claude Code's complex tool suite:
- **Automatic Tool Description Compaction:** Trims verbose multi-paragraph usage examples and `<example>` blocks from built-in Claude Code tool descriptions down to their core summary paragraph (`compact_tool_descriptions=True` by default for `ollama`, `lmstudio`, and `llamacpp`), saving thousands of context tokens while keeping parameter JSON Schemas and `required` fields 100% untouched.
- **Lenient Tool-Call JSON Repair (`repair_tool_arguments`):** Before emitting tool arguments downstream, automatically strips accidental markdown code fences (`` ```json ... ``` ``), removes trailing commas outside string literals, and coerces stringified booleans (`"true"` / `"false"`) and numbers (`"42"`) strictly when the target property in `input_schema` expects `boolean`, `integer`, or `number`. Valid JSON passes through untouched.

---

## Quick Start

### 1. Installation

Clone the repository and install **Dipo Code** in editable mode (Python 3.12+ supported):

```bash
git clone https://github.com/YOUR_GITHUB_USERNAME/dipo-claude-code.git
cd dipo-claude-code
pip install -e . --no-build-isolation
```

*(Or with `uv`: `uv pip install -e . --no-build-isolation`)*

### 2. Start Dipo Code Proxy & Admin Dashboard

```bash
dipo-code
```

This launches the local proxy server on `http://127.0.0.1:8082` and opens the **Dipo Proxy Control** Admin UI at:
- **Main Dashboard:** `http://127.0.0.1:8082/admin`
- **Persistent Memory Manager:** `http://127.0.0.1:8082/admin/memory`

### 3. Launch Claude Code with Dipo Proxy

```bash
dipo-claude
```

### 4. Run Diagnostics

```bash
dipo-doctor
```

---

## CLI Commands Reference

| Command | Description |
| :--- | :--- |
| `dipo-code` | Start the Dipo Code proxy server and open the Admin Dashboard (`http://127.0.0.1:8082/admin`). |
| `dipo-claude` | Launch Claude Code pre-configured to route through Dipo Code with Persistent Memory & Prompt Caching. |
| `dipo-doctor` | Generate and copy a local diagnostic report (or pass `--disconnect-integrations` to clean up IDE hooks). |
| `dipo-desktop` | Launch the system tray / menu-bar desktop controller. |

*(Legacy aliases `fcc-server`, `fcc-claude`, and `fcc-doctor` remain supported for backward compatibility.)*

---

## Persistent Memory Commands

You can use these commands directly inside **Claude Code CLI**, **Claude Desktop**, or **Telegram/Discord** sessions routed through Dipo Code:

- **Save a memory explicitly:**
  ```text
  /remember Always use pytest, ruff, and frozen dataclasses with slots=True.
  /remember --global Prefer concise answers with clickable file links.
  /remember --project We use SQLite WAL + FTS5 in src/free_claude_code/memory/.
  ```
- **List or search stored memories:**
  ```text
  /memories
  /memories sqlite
  ```
- **Delete specific memories or clear all:**
  ```text
  /forget sqlite
  /forget mem_a1b2c3d4e5f6
  /forget --all
  ```

---

## Dipo Proxy Control (Admin Dashboard)

Navigate to `http://127.0.0.1:8082/admin` while `dipo-code` is running:

1. **Providers:** Configure API keys, OAuth accounts (ChatGPT / GitHub Copilot), or local endpoints (Ollama, LM Studio, llama.cpp).
2. **Model Config:** Map Claude tiers (`Fable`, `Opus`, `Sonnet`, `Haiku`) to any provider/model and configure ordered multi-provider fallback chains.
3. **Messaging:** Connect Telegram or Discord bots with voice-note transcription.
4. **Integrations:** One-click setup for VS Code Chat, Claude Code in VS Code, JetBrains ACP, Codex App, and Claude Desktop.
5. **Code Sessions:** Run native browser-based coding sessions.
6. **Memory:** Search memories via FTS5, filter by scope (`Global`, `Project`, `Session`), add new rules, edit existing entries, or clear memory storage.

---

## Supported Providers

Dipo Code supports 60+ providers out of the box, including:
- **Cloud & Gateways:** NVIDIA NIM, OpenRouter, OpenAI API, Anthropic, Google AI Studio (Gemini), Google Vertex AI, Azure OpenAI, Amazon Bedrock, DeepSeek, Groq, Mistral, Codestral, xAI (Grok), Together AI, Fireworks, DeepInfra, SiliconFlow, Alibaba Cloud, QwenCloud, Cerebras, SambaNova, Cohere, Perplexity, Hugging Face, Vercel AI Gateway, Cloudflare Workers AI.
- **Connected Accounts (OAuth):** OpenAI / ChatGPT Subscription, GitHub Copilot.
- **Local LLM Engines:** Ollama (`http://localhost:11434`), LM Studio (`http://localhost:1234/v1`), llama.cpp (`http://localhost:8080/v1`), plus any custom OpenAI-compatible or Anthropic-compatible endpoint.

---

## Running Tests

Run the unit test suite for the Persistent Memory Layer, Universal Prompt Caching, and Lenient Tool-Call Repair:

```bash
pytest -o addopts="" --noconftest tests/memory/test_memory_layer.py tests/providers/test_converter.py tests/core/test_chat_tool_buffer.py -v
```

---

## License & Attribution

Licensed under the [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE).
Customized, extended, and maintained by **Mohamed Dipo** ([`https://github.com/YOUR_GITHUB_USERNAME/dipo-claude-code`](https://github.com/YOUR_GITHUB_USERNAME/dipo-claude-code)).
