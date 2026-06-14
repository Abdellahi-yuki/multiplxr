import os
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class ModelRoute:
    name: str
    provider: str = ""
    model: str = ""
    api_keys: list[str] = field(default_factory=list)
    base_url: str = ""
    auth_header: str = "Authorization"

    _backoff: list[float] = field(default_factory=list, init=False, repr=False, compare=False)
    _last_used: list[float] = field(default_factory=list, init=False, repr=False, compare=False)
    _last_status: list[int] = field(default_factory=list, init=False, repr=False, compare=False)
    _last_key_idx: int = field(default=-1, init=False, repr=False, compare=False)

    _BASE_BACKOFF: float = field(default=1.0, init=False, repr=False, compare=False)
    _MAX_BACKOFF: float = field(default=30.0, init=False, repr=False, compare=False)

    def __post_init__(self):
        n = len(self.api_keys)
        self._backoff = [0.0] * n
        self._last_used = [0.0] * n
        self._last_status = [0] * n

    @property
    def key_count(self) -> int:
        return len(self.api_keys)

    def select_key(self) -> tuple[int, float]:
        now = time.time()
        best_idx = -1
        best_available = float("inf")
        best_last_used = float("inf")

        for i in range(len(self.api_keys)):
            blocked_until = self._last_used[i] + self._backoff[i]

            if blocked_until <= now:
                if best_idx == -1 or self._last_used[i] < best_last_used:
                    best_idx = i
                    best_available = 0.0
                    best_last_used = self._last_used[i]
            else:
                wait = blocked_until - now
                if best_available > 0 and wait < best_available:
                    best_idx = i
                    best_available = wait

        if best_idx == -1:
            best_idx = 0
            best_available = self._backoff[0]

        self._last_used[best_idx] = now
        self._last_key_idx = best_idx
        return best_idx, best_available

    def record_status(self, idx: int, status: int):
        if 0 <= idx < len(self._last_status):
            self._last_status[idx] = status
        if status == 429:
            self._record_429(idx)
        else:
            self._record_success(idx)

    def _record_success(self, idx: int):
        if 0 <= idx < len(self._backoff):
            self._backoff[idx] = 0.0

    def _record_429(self, idx: int):
        if 0 <= idx < len(self._backoff):
            current = self._backoff[idx]
            if current == 0.0:
                self._backoff[idx] = self._BASE_BACKOFF
            else:
                self._backoff[idx] = min(current * 2, self._MAX_BACKOFF)

    def backoff_summary(self) -> str:
        parts = []
        for i in range(len(self.api_keys)):
            b = self._backoff[i]
            if b > 0:
                parts.append(f"key{i + 1}={b:.1f}s")
        return ", ".join(parts) if parts else "all clear"


@dataclass
class Config:
    host: str = "127.0.0.1"
    port: int = 8080
    log_level: str = "INFO"
    models: list[ModelRoute] = field(default_factory=list)


PROVIDER_URLS = {
    "openai":    "https://api.openai.com",
    "anthropic": "https://api.anthropic.com",
    "mistral":   "https://api.mistral.ai/v1",
    "groq":      "https://api.groq.com/openai/v1",
    "together":  "https://api.together.xyz/v1",
    "deepseek":  "https://api.deepseek.com/v1",
    "google":    "https://generativelanguage.googleapis.com/v1beta",
    "cohere":    "https://api.cohere.com/v1",
    "xai":       "https://api.x.ai/v1",
    "github":    "https://models.inference.ai.azure.com",
    "azure":     None,
}

ANTHROPIC_PROVIDERS = {"anthropic"}


def _resolve_env(value: str) -> str:
    if value.startswith("env:"):
        return os.environ.get(value[4:], "")
    return value


def _parse_model_string(model: str) -> tuple[str, str]:
    if "/" in model:
        parts = model.split("/", 1)
        return parts[0].lower(), parts[1]
    return "", model


def _load_toml(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def _load_yaml(path: Path) -> dict:
    with open(path) as f:
        return yaml.safe_load(f) or {}


def load(path: Path) -> Config:
    if not path.exists():
        return Config()

    ext = path.suffix.lower()
    if ext in (".yaml", ".yml"):
        data = _load_yaml(path)
    elif ext == ".toml":
        data = _load_toml(path)
    else:
        raise ValueError(f"Unsupported config format: {ext}")

    cfg = Config()

    proxy_cfg = data.get("proxy", {})
    cfg.host = str(proxy_cfg.get("host", cfg.host))
    cfg.port = int(proxy_cfg.get("port", cfg.port))
    cfg.log_level = str(proxy_cfg.get("log_level", cfg.log_level))

    models_data = data.get("models") or data.get("model_list") or []

    if isinstance(models_data, dict):
        models_data = [models_data]

    for entry in models_data:
        if not isinstance(entry, dict):
            continue
        route = _parse_model_entry(entry)
        if route is not None:
            cfg.models.append(route)

    return cfg


def _parse_model_entry(entry: dict) -> ModelRoute | None:
    params = entry.get("litellm_params") or entry
    name = str(entry.get("name") or entry.get("model_name") or params.get("name", ""))
    model_str = str(params.get("model", ""))

    if not name and not model_str:
        return None
    if not model_str:
        return None

    provider, model_name = _parse_model_string(model_str)

    api_keys = params.get("api_keys") or params.get("api_key") or []
    if isinstance(api_keys, str):
        api_keys = [api_keys]
    api_keys = [_resolve_env(k) for k in api_keys]

    base_url = ""
    if "base_url" in params:
        base_url = _resolve_env(str(params["base_url"]))
    elif provider and provider in PROVIDER_URLS:
        base_url = PROVIDER_URLS[provider]

    route = ModelRoute(
        name=name or model_name,
        provider=provider,
        model=model_name or model_str,
        api_keys=api_keys,
        base_url=base_url,
    )

    if provider in ANTHROPIC_PROVIDERS:
        route.auth_header = "x-api-key"
    elif provider == "azure":
        route.auth_header = "api-key"

    return route


def generate_template_toml() -> str:
    return r"""# Multiplxr Proxy Configuration

[proxy]
host = "127.0.0.1"
port = 8080
log_level = "info"

# Define one or more models
[[models]]
name = "gpt-4o"
model = "openai/gpt-4o"
api_keys = ["env:OPENAI_API_KEY"]

# With multiple keys for 429 fallback:
# [[models]]
# name = "mistral-small"
# model = "mistral/mistral-small-2603"
# api_keys = ["env:MISTRAL_KEY_1", "env:MISTRAL_KEY_2"]

# [[models]]
# name = "claude-3-sonnet"
# model = "anthropic/claude-3-sonnet-20240229"
# api_keys = ["env:ANTHROPIC_API_KEY"]

# You can also override base_url per model:
# [[models]]
# name = "my-model"
# model = "openai/gpt-4o"
# api_keys = ["sk-..."]
# base_url = "http://localhost:1234/v1"
"""


def generate_template_yaml() -> str:
    return r"""# Multiplxr Proxy Configuration

proxy:
  host: 127.0.0.1
  port: 8080
  log_level: info

model_list:
  - model_name: gpt-4o
    litellm_params:
      model: openai/gpt-4o
      api_keys:
        - env:OPENAI_API_KEY

  # With multiple keys for 429 fallback:
  # - model_name: mistral-small
  #   litellm_params:
  #     model: mistral/mistral-small-2603
  #     api_keys:
  #       - env:MISTRAL_KEY_1
  #       - env:MISTRAL_KEY_2

  # - model_name: claude-3-sonnet
  #   litellm_params:
  #     model: anthropic/claude-3-sonnet-20240229
  #     api_keys:
  #       - env:ANTHROPIC_API_KEY
"""


def generate_template(path: Path) -> str:
    if path.suffix.lower() in (".yaml", ".yml"):
        return generate_template_yaml()
    return generate_template_toml()
