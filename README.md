# Multiplxr Proxy

**Local proxy for forwarding OpenCode requests to LLM providers** with automatic multi-key rotation and rate-limit (HTTP 429) fallback.

## Features

- **Multi-key rotation** — assign multiple API keys per model; on 429, automatically falls through to the next key
- **Exponential backoff** — per-key backoff doubles on each 429 (1s → 2s → 4s → ... → 30s max), resets on success
- **Headless mode** — lightweight CLI server logging to stderr
- **TUI dashboard** — Textual-based terminal UI with live log streaming, key status tree, per-key backoff indicators, and start/stop control
- **Provider-aware auth** — auto-selects `Authorization: Bearer`, `x-api-key` (Anthropic), or `api-key` (Azure) as needed
- **litellm-compatible config** — uses familiar `model_list` / `litellm_params` schema; supports YAML and TOML
- **Env-var secrets** — reference API keys via `env:VARIABLE_NAME` instead of storing them in config files

## Installation

```bash
git clone <repo-url>
cd multiplxr
uv sync
```

Or with pip:

```bash
pip install .
```

Requires Python >= 3.11.

## Quick Start

### 1. Generate a config template

```bash
multiplxr-proxy init -o config.yaml
```

### 2. Edit the config

```yaml
proxy:
  host: 127.0.0.1
  port: 8000
  log_level: info

model_list:
  - model_name: gpt-4o
    litellm_params:
      model: openai/gpt-4o
      api_keys:
        - env:OPENAI_API_KEY

  - model_name: mistral-small
    litellm_params:
      model: mistral/mistral-small-2603
      api_keys:
        - env:MISTRAL_KEY_1
        - env:MISTRAL_KEY_2
```

Set your API keys as environment variables (or paste them directly):

```bash
export OPENAI_API_KEY="sk-..."
export MISTRAL_KEY_1="..."
export MISTRAL_KEY_2="..."
```

### 3. Start the proxy

**Headless mode:**

```bash
multiplxr-proxy start
```

**TUI mode:**

```bash
multiplxr-proxy tui
# or -c for config file
multiplxr-proxy tui -c config.yaml
```

### 4. Point your client at the proxy

Configure OpenCode (or any OpenAI-compatible client) to use:

```
http://127.0.0.1:8000
```

## CLI Reference

```
Usage: multiplxr-proxy [OPTIONS] COMMAND [ARGS]...

Commands:
  start  Start the proxy server (headless)
  tui    Start the proxy with a TUI dashboard
  init   Generate a default config file
```

### `start`

| Option | Default | Description |
|---|---|---|
| `-c, --config` | `config.yaml` | Path to config file (`.yaml`, `.yml`, or `.toml`) |
| `--host` | from config | Override host |
| `-p, --port` | from config | Override port |
| `--log-level` | from config | One of `DEBUG`, `INFO`, `WARNING`, `ERROR` |

### `tui`

| Option | Default | Description |
|---|---|---|
| `-c, --config` | `config.yaml` | Path to config file |
| `--host` | from config | Override host |
| `-p, --port` | from config | Override port |

### `init`

| Option | Default | Description |
|---|---|---|
| `-o, --output` | `multiplxr-proxy.toml` | Output path |
| `-f, --format` | inferred | `toml` or `yaml` |

## Configuration

The config file uses a litellm-compatible schema. Keys can be specified directly or prefixed with `env:` to load from environment variables.

### Proxy section

```yaml
proxy:
  host: 127.0.0.1    # Listen address
  port: 8000          # Listen port
  log_level: info     # Log level
```

### Models

```yaml
model_list:
  - model_name: <alias>           # Name exposed to the client
    litellm_params:
      model: <provider>/<name>    # e.g. "mistral/mistral-small-2603"
      api_keys:                   # List of keys (tried in rotation on 429)
        - "env:MY_KEY_1"
        - "env:MY_KEY_2"
      base_url: <url>             # Optional override
```

### Supported providers

| Provider | Default base URL |
|---|---|
| `openai` | `https://api.openai.com` |
| `anthropic` | `https://api.anthropic.com` |
| `mistral` | `https://api.mistral.ai/v1` |
| `groq` | `https://api.groq.com/openai/v1` |
| `together` | `https://api.together.xyz/v1` |
| `deepseek` | `https://api.deepseek.com/v1` |
| `google` | `https://generativelanguage.googleapis.com/v1beta` |
| `cohere` | `https://api.cohere.com/v1` |
| `xai` | `https://api.x.ai/v1` |
| `github` | `https://models.inference.ai.azure.com` |
| `azure` | (requires explicit `base_url`) |

## How multi-key rotation works

1. For each request, `ModelRoute.select_key()` picks the **least-recently-used key** that isn't in backoff.
2. If a key returns HTTP 429, its backoff doubles: 1s → 2s → 4s → ... → 30s max.
3. On success, the key's backoff resets to 0.
4. If all keys are cooling down, the proxy waits for the shortest remaining backoff and retries.
5. The TUI shows per-key backoff status in real time.

## Endpoints

| Path | Method | Description |
|---|---|---|
| `/v1/models` | GET | Lists configured models (OpenAI-compatible response) |
| `/health` | GET | Health check — returns `{"status": "ok"}` |
| `/*` | Any | Proxied to the upstream provider |

## TUI usage

- **Start/Stop** — toggle button in the header to start/stop the proxy server
- **Log panel** — real-time scrollable log with color-coded levels
- **Key status tree** — shows per-model, per-key status and backoff timers
- **`q`** — quit
- **`c`** — copy selection
- **`Ctrl+B`** — toggle side panel

## Development

```bash
git clone <repo-url>
cd multiplxr
uv sync
```

Project structure:

```
multiplxr/
├── src/multiplxr_proxy/
│   ├── __init__.py
│   ├── __main__.py      # python -m entry point
│   ├── cli.py            # CLI commands (start, tui, init)
│   ├── config.py         # Config loading, ModelRoute with key rotation
│   ├── logger.py         # Logging setup
│   ├── server.py         # Async HTTP proxy (aiohttp)
│   └── tui.py            # Textual TUI dashboard
├── pyproject.toml
├── uv.lock
└── example.config.yaml   # Example configuration
```
