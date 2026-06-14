import asyncio
from datetime import datetime
import logging
from collections import deque
from pathlib import Path

from rich.text import Text
from rich.style import Style
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, ScrollableContainer, Vertical
from textual.widgets import Button, Static, Tree
from textual.reactive import reactive

from .config import Config, load
from .server import run as run_server

log = logging.getLogger("multiplxr")

TOKYO_BG = "#1a1b26"
TOKYO_BG_DARK = "#16161e"
TOKYO_FG = "#a9b1d6"
TOKYO_BLUE = "#7aa2f7"
TOKYO_GREEN = "#9ece6a"
TOKYO_RED = "#f7768e"
TOKYO_GRAY = "#565f89"
TOKYO_ORANGE = "#ff9e64"
TOKYO_PURPLE = "#bb9af7"
TOKYO_CYAN = "#7dcfff"


class TuiLogHandler(logging.Handler):
    def __init__(self, maxlen: int = 500):
        super().__init__()
        self.records: deque[logging.LogRecord] = deque(maxlen=maxlen)

    def emit(self, record: logging.LogRecord) -> None:
        record.asctime = datetime.fromtimestamp(record.created).strftime("%H:%M:%S")
        self.records.append(record)


class ProxyTUI(App):
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("ctrl+b", "toggle_side", "Side Panel"),
        Binding("c", "copy", "Copy"),
    ]

    CSS = f"""
    Screen {{
        background: {TOKYO_BG};
    }}
    #main-box {{
        height: 1fr;
    }}
    #log-box {{
        width: 1fr;
        layout: vertical;
        background: {TOKYO_BG};
        overflow-y: scroll;
        scrollbar-gutter: stable;
        scrollbar-size-vertical: 1;
        scrollbar-color: transparent transparent;
        scrollbar-color-hover: transparent transparent;
    }}
    #log-box .log-entry {{
        background: #15161f;
        margin: 0 1 1 1;
        padding: 1 2;
    }}
    #side-box {{
        width: 51;
        background: {TOKYO_BG_DARK};
        border: none;
    }}
    #side-box.hidden {{
        display: none;
    }}
    #side-tree {{
        height: 1fr;
    }}
    #btn-row {{
        height: auto;
        align-horizontal: center;
        margin: 1 0;
    }}
    #toggle-btn {{
        background: {TOKYO_RED};
        color: {TOKYO_BG};
        border: none;
        padding: 1 3;
    }}
    #toggle-btn:focus {{
        text-style: none;
        border: none;
        background: {TOKYO_RED};
        padding: 1 3;
    }}
    #toggle-btn.start {{
        background: {TOKYO_GREEN};
        border: none;
        padding: 1 3;
    }}
    #toggle-btn.start:focus {{
        background: {TOKYO_GREEN};
        border: none;
        padding: 1 3;
    }}
    #stats-bar {{
        height: 1;
        background: {TOKYO_BG_DARK};
        color: {TOKYO_GRAY};
        padding: 0 1;
        dock: top;
    }}
    #footer {{
        height: 1;
        background: {TOKYO_BG_DARK};
        color: {TOKYO_GRAY};
        padding: 0 1;
        dock: bottom;
    }}
    Tree {{
        background: transparent;
        border: none;
        padding: 0 1;
    }}
    Tree .tree--guides {{
        color: transparent;
    }}
    Tree > .tree--label {{
        color: {TOKYO_FG};
    }}
    Tree > .tree--highlight {{
        background: {TOKYO_BG};
        color: {TOKYO_BLUE};
    }}
    Tree > .tree--cursor {{
        background: {TOKYO_BG};
    }}
    """

    stats_total: reactive[int] = reactive(0)
    stats_200: reactive[int] = reactive(0)
    stats_429: reactive[int] = reactive(0)
    stats_4xx: reactive[int] = reactive(0)
    stats_5xx: reactive[int] = reactive(0)

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.log_handler = TuiLogHandler()
        self.stop_event = asyncio.Event()
        self.cancel_event = asyncio.Event()
        self.server_online = False
        self._node_map: dict[tuple[str, int], object] = {}
        self._proxy_task: asyncio.Task | None = None
        self._last_entry: Static | None = None

    def compose(self) -> ComposeResult:
        yield Static(id="stats-bar")
        with Horizontal(id="main-box"):
            with ScrollableContainer(id="log-box"):
                pass
            with Vertical(id="side-box"):
                yield Tree("Models", id="side-tree")
                with Horizontal(id="btn-row"):
                    yield Button("Stop Proxy", id="toggle-btn")
        yield Static(id="footer")

    def on_mount(self) -> None:
        root_logger = logging.getLogger("multiplxr")
        root_logger.addHandler(self.log_handler)
        for handler in root_logger.handlers[:]:
            if isinstance(handler, logging.StreamHandler):
                root_logger.removeHandler(handler)

        tree = self.query_one("#side-tree", Tree)
        tree.show_guides = False
        self._build_tree()
        self.set_interval(0.3, self._process_logs)
        self.set_interval(0.5, self._refresh_side)
        self.set_interval(1, self._refresh_stats)
        self._update_stats_bar()
        self._update_footer()
        try:
            self._start_proxy()
        except Exception:
            import traceback
            traceback.print_exc()

    def _build_tree(self) -> None:
        tree = self.query_one("#side-tree", Tree)
        tree.root.expand()
        self._node_map.clear()
        for model in self.cfg.models:
            label = f"{model.name}  ({model.key_count} keys)"
            model_node = tree.root.add(label)
            model_node.data = {"type": "model", "model_name": model.name}
            for i in range(model.key_count):
                key_node = model_node.add("", allow_expand=False)
                key_node.data = {"type": "key", "model_name": model.name, "key_idx": i}
                self._node_map[(model.name, i)] = key_node

    def _refresh_side(self) -> None:
        for model in self.cfg.models:
            for i in range(model.key_count):
                node = self._node_map.get((model.name, i))
                if node is None:
                    continue
                backoff = model._backoff[i]
                status = model._last_status[i] if i < len(model._last_status) else 0
                is_active = model._last_key_idx == i

                parts = [f"key{i + 1}"]
                if backoff > 0:
                    parts.append(f"({backoff:.1f}s)")
                label = " ".join(parts)

                if is_active:
                    node.label = Text(label, Style(color=TOKYO_BLUE))
                elif status == 429 or backoff > 0:
                    node.label = Text(f"● {label}", Style(color=TOKYO_RED))
                elif status >= 400:
                    node.label = Text(f"● {label}", Style(color=TOKYO_ORANGE))
                else:
                    node.label = Text(f"○ {label}", Style(color=TOKYO_GRAY))

    def _process_logs(self) -> None:
        log_box = self.query_one("#log-box")
        count = 0
        while self.log_handler.records:
            try:
                record = self.log_handler.records.popleft()
                styled = self._style_log(record)
                entry = Static(styled, classes="log-entry")
                log_box.mount(entry)
                self._last_entry = entry
                count += 1
            except Exception:
                import traceback
                traceback.print_exc()

        if count:
            try:
                log_box.scroll_end(animate=False)
            except Exception:
                import traceback
                traceback.print_exc()

        children = log_box.children
        if len(children) > 2000:
            for child in children[: len(children) - 2000]:
                child.remove()

    def _style_log(self, record: logging.LogRecord) -> Text:
        msg = record.getMessage()
        ts = record.asctime

        if "429" in msg and "<- " in msg:
            style = Style(color=TOKYO_RED)
            prefix = "✗"
            self.stats_429 += 1
        elif "<- 200" in msg:
            style = Style(color=TOKYO_GREEN)
            prefix = "✓"
            self.stats_200 += 1
        elif "<- 4" in msg or "<- 5" in msg:
            style = Style(color=TOKYO_ORANGE)
            prefix = "!"
        elif "-> " in msg:
            style = Style(color=TOKYO_CYAN)
            prefix = "→"
            self.stats_total += 1
        elif "429" in msg:
            style = Style(color=TOKYO_RED)
            prefix = "!"
        else:
            style = Style(color=TOKYO_GRAY)
            prefix = "·"

        return Text(f"{prefix} {msg}", style=style)

    def _refresh_stats(self) -> None:
        self._update_stats_bar()

    def _update_stats_bar(self) -> None:
        bar = self.query_one("#stats-bar", Static)
        total = self.stats_total
        ok = self.stats_200
        rate_limited = self.stats_429
        other = total - ok - rate_limited
        text = (
            f"  [bold {TOKYO_FG}]requests: {total}[/]"
            f"  [{TOKYO_GREEN}]200: {ok}[/]"
            f"  [{TOKYO_RED}]429: {rate_limited}[/]"
            f"  [{TOKYO_GRAY}]other: {other}[/]"
        )
        bar.update(text)

    def _update_footer(self) -> None:
        try:
            footer = self.query_one("#footer", Static)
        except Exception:
            return
        status_color = TOKYO_GREEN if self.server_online else TOKYO_RED
        status_text = "online" if self.server_online else "offline"
        text = (
            f"  [bold {TOKYO_BLUE}]multiplxr-proxy[/]"
            f"  [{TOKYO_GRAY}]|[/]"
            f"  {self.cfg.host}:{self.cfg.port}"
            f"  [{TOKYO_GRAY}]|[/]"
            f"  [{status_color}]● {status_text}[/]"
            f"  [{TOKYO_GRAY}]|[/]"
            f"  [{TOKYO_PURPLE}]q[/] quit"
        )
        footer.update(text)

    def action_copy(self) -> None:
        target = self.focused if self.focused and self.focused.has_class("log-entry") else self._last_entry
        if target and target.renderable:
            text = str(target.renderable)
            self.copy_to_clipboard(text)
            self._show_toast("copied ✓")

    def _show_toast(self, msg: str) -> None:
        bar = self.query_one("#stats-bar", Static)
        bar.update(f"  [bold {TOKYO_GREEN}]{msg}[/]")
        self.set_timer(2.0, self._update_stats_bar)

    def watch_stats_total(self) -> None:
        self._update_stats_bar()

    async def _proxy_runner(self) -> None:
        try:
            await run_server(self.cfg, self.stop_event, cancel_event=self.cancel_event)
        except Exception as e:
            log.error(f"Proxy error: {e}")
        finally:
            self.server_online = False
            self._update_button()
            self._update_footer()

    def _start_proxy(self) -> None:
        self.stop_event.clear()
        self.cancel_event.clear()
        self._proxy_task = asyncio.create_task(self._proxy_runner())
        self.server_online = True
        self._update_button()
        self._update_footer()

    async def _stop_proxy(self) -> None:
        self.cancel_event.set()
        self.stop_event.set()
        if self._proxy_task and not self._proxy_task.done():
            try:
                await asyncio.wait_for(self._proxy_task, timeout=5.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._proxy_task.cancel()
                try:
                    await self._proxy_task
                except (asyncio.CancelledError):
                    pass

    def _update_button(self) -> None:
        try:
            btn = self.query_one("#toggle-btn", Button)
        except Exception:
            return
        if self.server_online:
            btn.label = "Stop Proxy"
            btn.remove_class("start")
        else:
            btn.label = "Start Proxy"
            btn.add_class("start")

    async def action_toggle_proxy(self) -> None:
        if self.server_online:
            await self._stop_proxy()
        else:
            self._start_proxy()

    async def action_quit(self) -> None:
        if self.server_online:
            await self._stop_proxy()
        self.exit()

    def action_toggle_side(self) -> None:
        self.query_one("#side-box").toggle_class("hidden")

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        node = event.node
        if node.data and node.data.get("type") == "model":
            node.toggle()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "toggle-btn":
            await self.action_toggle_proxy()
