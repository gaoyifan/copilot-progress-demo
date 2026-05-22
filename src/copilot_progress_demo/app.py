from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass
from enum import Enum
from typing import TypeVar, TextIO

from rich.console import Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical
from textual.widgets import Button, Footer, Header, Static

OSC_TITLE_PUSH = "\033[22;2t"
OSC_TITLE_POP = "\033[23;2t"
OSC_PROGRESS_CLEAR = "\033]9;4;0;0\a"
OSC_PROGRESS_INDETERMINATE = "\033]9;4;3;0\a"
KEEPALIVE_SECONDS = 5.0
AUTO_STEP_SECONDS = 0.08
RENDER_INTERVAL_SECONDS = 1 / 30

EnumT = TypeVar("EnumT", bound=Enum)


class ProgressMode(Enum):
    INDETERMINATE = ("indeterminate", "Copilot-like marquee", "thinking", 3, False)
    SUCCESS = ("success", "Green determinate", "ready", 1, True)
    WARNING = ("warning", "Yellow determinate", "review", 4, True)
    ERROR = ("error", "Red determinate", "blocked", 2, True)

    def __init__(
        self,
        label: str,
        help_text: str,
        title_word: str,
        osc_state: int,
        supports_percent: bool,
    ) -> None:
        self.label = label
        self.help_text = help_text
        self.title_word = title_word
        self.osc_state = osc_state
        self.supports_percent = supports_percent

    def osc_sequence(self, percent: int) -> str:
        if not self.supports_percent:
            return OSC_PROGRESS_INDETERMINATE
        return f"\033]9;4;{self.osc_state};{percent}\a"


class TitleStyle(Enum):
    COPILOT = "copilot"
    MINIMAL = "minimal"
    DEBUG = "debug"

    def format_title(self, state: "DemoState") -> str:
        if state.visible:
            status = state.mode.title_word
            percent = (
                f" {state.progress_value():>3d}%"
                if state.mode.supports_percent
                else ""
            )
        else:
            status = "idle"
            percent = ""

        if self is TitleStyle.COPILOT:
            return f"Copilot Demo: {status}{percent}"
        if self is TitleStyle.MINIMAL:
            return f"{state.mode.label}{percent}" if state.visible else "copilot demo"
        return (
            "copilot-progress-demo"
            f" | mode={state.mode.label}"
            f" | active={'yes' if state.visible else 'no'}"
            f"{f' | progress={state.progress_value()}%' if state.visible and state.mode.supports_percent else ''}"
        )


class VisualStyle(Enum):
    COPILOT = "copilot"
    NEON = "neon"
    MONO = "mono"

    @property
    def accent(self) -> str:
        if self is VisualStyle.COPILOT:
            return "#58a6ff"
        if self is VisualStyle.NEON:
            return "#22d3ee"
        return "#e5e7eb"

    @property
    def panel(self) -> str:
        if self is VisualStyle.COPILOT:
            return "#1f2937"
        if self is VisualStyle.NEON:
            return "#3b0764"
        return "#4b5563"

    @property
    def muted(self) -> str:
        if self is VisualStyle.COPILOT:
            return "#94a3b8"
        if self is VisualStyle.NEON:
            return "#c084fc"
        return "#9ca3af"

    @property
    def track(self) -> str:
        if self is VisualStyle.COPILOT:
            return "#334155"
        if self is VisualStyle.NEON:
            return "#1f2937"
        return "#6b7280"

    def mode_color(self, mode: ProgressMode) -> str:
        palette = {
            ProgressMode.INDETERMINATE: {
                VisualStyle.COPILOT: "#7dd3fc",
                VisualStyle.NEON: "#67e8f9",
                VisualStyle.MONO: "#ffffff",
            },
            ProgressMode.SUCCESS: {
                VisualStyle.COPILOT: "#2ea043",
                VisualStyle.NEON: "#10b981",
                VisualStyle.MONO: "#ffffff",
            },
            ProgressMode.WARNING: {
                VisualStyle.COPILOT: "#d29922",
                VisualStyle.NEON: "#f59e0b",
                VisualStyle.MONO: "#ffffff",
            },
            ProgressMode.ERROR: {
                VisualStyle.COPILOT: "#f85149",
                VisualStyle.NEON: "#ef4444",
                VisualStyle.MONO: "#ffffff",
            },
        }
        return palette[mode][self]


@dataclass
class DemoState:
    mode: ProgressMode
    title_style: TitleStyle
    visual_style: VisualStyle
    progress: int
    visible: bool
    update_title: bool
    auto_advance: bool = False
    auto_direction: int = 1
    status_message: str = "Ready"
    last_effect_signature: tuple[bool, ProgressMode, int] | None = None
    last_effect_at: float = 0.0
    last_auto_step_at: float = 0.0
    title_active: bool = False
    last_title: str | None = None

    def progress_value(self) -> int:
        return max(0, min(100, self.progress))

    def effect_sequence(self) -> str:
        if not self.visible:
            return OSC_PROGRESS_CLEAR
        return self.mode.osc_sequence(self.progress_value())

    def title_text(self) -> str:
        return self.title_style.format_title(self)

    def toggle_visible(self) -> None:
        self.visible = not self.visible
        self.status_message = "Progress enabled" if self.visible else "Progress cleared"

    def set_mode(self, mode: ProgressMode) -> None:
        self.mode = mode
        if not mode.supports_percent:
            self.auto_advance = False
        self.status_message = f"Mode switched to {mode.label}"

    def adjust_progress(self, delta: int) -> None:
        if not self.mode.supports_percent:
            self.status_message = "Percent is not used in indeterminate mode"
            return
        self.progress = max(0, min(100, self.progress + delta))
        self.status_message = f"Progress set to {self.progress}%"

    def reset_progress(self) -> None:
        self.progress = 0
        self.auto_direction = 1
        self.status_message = "Progress reset to 0%"

    def toggle_auto_advance(self) -> None:
        if not self.mode.supports_percent:
            self.status_message = "Auto-advance is only available for determinate modes"
            return
        self.auto_advance = not self.auto_advance
        self.status_message = (
            "Auto-advance enabled" if self.auto_advance else "Auto-advance disabled"
        )

    def clear_progress(self) -> None:
        self.visible = False
        self.auto_advance = False
        self.status_message = "Progress cleared"

    def toggle_title_updates(self) -> None:
        self.update_title = not self.update_title
        self.status_message = (
            "Title updates enabled"
            if self.update_title
            else "Title updates disabled"
        )

    def cycle_title_style(self) -> None:
        self.title_style = cycle_enum(self.title_style)
        self.status_message = f"Title style switched to {self.title_style.value}"

    def cycle_visual_style(self) -> None:
        self.visual_style = cycle_enum(self.visual_style)
        self.status_message = f"Visual style switched to {self.visual_style.value}"

    def step_auto(self, now: float) -> bool:
        if not (self.visible and self.auto_advance and self.mode.supports_percent):
            return False
        if now - self.last_auto_step_at < AUTO_STEP_SECONDS:
            return False

        self.last_auto_step_at = now
        next_value = self.progress + self.auto_direction
        if next_value >= 100:
            next_value = 100
            self.auto_direction = -1
        elif next_value <= 0:
            next_value = 0
            self.auto_direction = 1

        self.progress = next_value
        return True


class TerminalEffects:
    def __init__(self, stream: TextIO | None = None) -> None:
        self.stream = stream or sys.__stdout__

    @property
    def supported(self) -> bool:
        return bool(getattr(self.stream, "isatty", lambda: False)()) and os.environ.get("TERM") != "dumb"

    def write(self, data: str) -> None:
        if not self.supported:
            return
        self.stream.write(data)
        self.stream.flush()

    def push_title(self) -> None:
        self.write(OSC_TITLE_PUSH)

    def pop_title(self) -> None:
        self.write(OSC_TITLE_POP)

    def set_title(self, title: str) -> None:
        safe_title = title.replace("\a", "").replace("\033", "")
        self.write(f"\033]2;{safe_title}\a")

    def set_progress(self, sequence: str) -> None:
        self.write(sequence)

    def clear_progress(self) -> None:
        self.write(OSC_PROGRESS_CLEAR)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Interactive demo for the Copilot CLI OSC 9;4 terminal progress effect.",
    )
    parser.add_argument(
        "--mode",
        choices=[mode.label for mode in ProgressMode],
        default=ProgressMode.INDETERMINATE.label,
        help="Initial progress mode.",
    )
    parser.add_argument(
        "--style",
        choices=[style.value for style in TitleStyle],
        default=TitleStyle.COPILOT.value,
        help="Initial terminal title style.",
    )
    parser.add_argument(
        "--visual-style",
        choices=[style.value for style in VisualStyle],
        default=VisualStyle.COPILOT.value,
        help="Initial Textual UI color style.",
    )
    parser.add_argument(
        "--percent",
        type=int,
        default=35,
        help="Initial percentage for determinate modes.",
    )
    parser.add_argument(
        "--no-title",
        action="store_true",
        help="Do not emit OSC title updates.",
    )
    parser.add_argument(
        "--hidden",
        action="store_true",
        help="Start with the progress indicator cleared.",
    )
    return parser.parse_args()


def get_mode(label: str) -> ProgressMode:
    return get_enum_by_value(ProgressMode, label)


def get_title_style(value: str) -> TitleStyle:
    return get_enum_by_value(TitleStyle, value)


def get_visual_style(value: str) -> VisualStyle:
    return get_enum_by_value(VisualStyle, value)


def get_enum_by_value(enum_type: type[EnumT], value: str) -> EnumT:
    for item in enum_type:
        item_value = getattr(item, "label", item.value)
        if item_value == value:
            return item
    raise ValueError(f"Unknown {enum_type.__name__}: {value}")


def cycle_enum(current: EnumT) -> EnumT:
    members = list(type(current))
    return members[(members.index(current) + 1) % len(members)]


def sync_effects(state: DemoState, effects: TerminalEffects, now: float) -> None:
    signature = (state.visible, state.mode, state.progress_value())
    should_refresh = (
        signature != state.last_effect_signature
        or (now - state.last_effect_at) >= KEEPALIVE_SECONDS
    )

    if should_refresh:
        if state.visible:
            effects.set_progress(state.effect_sequence())
        else:
            effects.clear_progress()
        state.last_effect_signature = signature
        state.last_effect_at = now

    if not state.update_title:
        if state.title_active:
            effects.pop_title()
            state.title_active = False
            state.last_title = None
        return

    title = state.title_text()
    if not state.title_active:
        effects.push_title()
        state.title_active = True
        effects.set_title(title)
        state.last_title = title
        return

    if title != state.last_title:
        effects.set_title(title)
        state.last_title = title


def cleanup_effects(state: DemoState, effects: TerminalEffects) -> None:
    effects.clear_progress()
    if state.title_active:
        effects.pop_title()
        state.title_active = False
        state.last_title = None


class ProgressDemoApp(App[None]):
    CSS = """
    Screen {
        layout: vertical;
        background: #0b1120;
    }

    #shell {
        layout: vertical;
        padding: 1 2;
        overflow-y: auto;
    }

    #hero {
        height: auto;
        margin-bottom: 1;
    }

    #mode-row, #action-row {
        height: auto;
        margin-bottom: 1;
    }

    #mode-row Button, #action-row Button {
        margin-right: 1;
        min-width: 18;
    }

    #panels {
        height: 1fr;
    }

    .column {
        width: 1fr;
        height: 1fr;
    }

    .panel {
        height: 1fr;
        margin-right: 1;
        margin-bottom: 1;
    }

    #status {
        height: auto;
        margin-top: 1;
    }
    """

    BINDINGS = [
        Binding("1", "set_indeterminate", "Indeterminate"),
        Binding("2", "set_success", "Success"),
        Binding("3", "set_warning", "Warning"),
        Binding("4", "set_error", "Error"),
        Binding("space", "toggle_progress", "Toggle progress"),
        Binding("left", "decrease_progress", "-5"),
        Binding("h", "decrease_progress", "-5"),
        Binding("right", "increase_progress", "+5"),
        Binding("l", "increase_progress", "+5"),
        Binding("a", "toggle_auto", "Auto"),
        Binding("r", "reset_progress", "Reset"),
        Binding("s", "cycle_title_style", "Title style"),
        Binding("v", "cycle_visual_style", "Visual style"),
        Binding("t", "toggle_title_updates", "OSC title"),
        Binding("c", "clear_progress", "Clear"),
        Binding("q", "quit_demo", "Quit"),
    ]

    def __init__(self, state: DemoState, effects: TerminalEffects) -> None:
        super().__init__()
        self.state = state
        self.effects = effects
        self.animation_frame = 0

    def compose(self) -> ComposeResult:
        yield Header(show_clock=False)
        with Container(id="shell"):
            yield Static(id="hero")
            with Horizontal(id="mode-row"):
                yield Button("1 Indeterminate", id="mode-indeterminate", variant="primary")
                yield Button("2 Success", id="mode-success", variant="success")
                yield Button("3 Warning", id="mode-warning", variant="warning")
                yield Button("4 Error", id="mode-error", variant="error")
            with Horizontal(id="action-row"):
                yield Button("Space Toggle", id="toggle-visible")
                yield Button("A Auto", id="toggle-auto")
                yield Button("R Reset", id="reset-progress")
                yield Button("S Title", id="cycle-title")
                yield Button("V Theme", id="cycle-visual")
                yield Button("T OSC Title", id="toggle-title")
                yield Button("C Clear", id="clear-progress")
            with Horizontal(id="panels"):
                with Vertical(classes="column"):
                    yield Static(id="overview", classes="panel")
                    yield Static(id="progress-panel", classes="panel")
                with Vertical(classes="column"):
                    yield Static(id="osc-panel", classes="panel")
                    yield Static(id="help-panel", classes="panel")
            yield Static(id="status")
        yield Footer()

    def on_mount(self) -> None:
        self.title = "Copilot Progress Demo"
        self.set_interval(RENDER_INTERVAL_SECONDS, self.advance_frame)
        self.refresh_view()

    def advance_frame(self) -> None:
        now = time.monotonic()
        self.animation_frame = (self.animation_frame + 1) % 10_000
        if self.state.step_auto(now):
            self.state.status_message = f"Auto-advance: {self.state.progress_value()}%"
        sync_effects(self.state, self.effects, now)
        self.refresh_view()

    def refresh_view(self) -> None:
        self.sub_title = (
            f"{self.state.mode.label} • {self.state.visual_style.value} • "
            f"{'visible' if self.state.visible else 'hidden'}"
        )
        self.query_one("#hero", Static).update(self.render_hero())
        self.query_one("#overview", Static).update(self.render_overview())
        self.query_one("#progress-panel", Static).update(self.render_progress_panel())
        self.query_one("#osc-panel", Static).update(self.render_osc_panel())
        self.query_one("#help-panel", Static).update(self.render_help_panel())
        self.query_one("#status", Static).update(self.render_status_panel())
        self.refresh_buttons()

    def refresh_buttons(self) -> None:
        mode_buttons = {
            ProgressMode.INDETERMINATE: self.query_one("#mode-indeterminate", Button),
            ProgressMode.SUCCESS: self.query_one("#mode-success", Button),
            ProgressMode.WARNING: self.query_one("#mode-warning", Button),
            ProgressMode.ERROR: self.query_one("#mode-error", Button),
        }
        for mode, button in mode_buttons.items():
            button.disabled = self.state.mode is mode

        toggle_visible = self.query_one("#toggle-visible", Button)
        toggle_visible.label = (
            f"Space {'Hide' if self.state.visible else 'Show'}"
        )

        toggle_auto = self.query_one("#toggle-auto", Button)
        toggle_auto.label = f"A Auto: {'on' if self.state.auto_advance else 'off'}"
        toggle_auto.disabled = not self.state.mode.supports_percent

        self.query_one("#reset-progress", Button).disabled = (
            not self.state.mode.supports_percent
        )
        self.query_one("#cycle-title", Button).label = (
            f"S Title: {self.state.title_style.value}"
        )
        self.query_one("#cycle-visual", Button).label = (
            f"V Theme: {self.state.visual_style.value}"
        )
        self.query_one("#toggle-title", Button).label = (
            f"T OSC title: {'on' if self.state.update_title else 'off'}"
        )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        actions = {
            "mode-indeterminate": self.action_set_indeterminate,
            "mode-success": self.action_set_success,
            "mode-warning": self.action_set_warning,
            "mode-error": self.action_set_error,
            "toggle-visible": self.action_toggle_progress,
            "toggle-auto": self.action_toggle_auto,
            "reset-progress": self.action_reset_progress,
            "cycle-title": self.action_cycle_title_style,
            "cycle-visual": self.action_cycle_visual_style,
            "toggle-title": self.action_toggle_title_updates,
            "clear-progress": self.action_clear_progress,
        }
        handler = actions.get(event.button.id or "")
        if handler is not None:
            handler()

    def action_set_indeterminate(self) -> None:
        self.state.set_mode(ProgressMode.INDETERMINATE)
        self.refresh_view()

    def action_set_success(self) -> None:
        self.state.set_mode(ProgressMode.SUCCESS)
        self.refresh_view()

    def action_set_warning(self) -> None:
        self.state.set_mode(ProgressMode.WARNING)
        self.refresh_view()

    def action_set_error(self) -> None:
        self.state.set_mode(ProgressMode.ERROR)
        self.refresh_view()

    def action_toggle_progress(self) -> None:
        self.state.toggle_visible()
        self.refresh_view()

    def action_toggle_auto(self) -> None:
        self.state.toggle_auto_advance()
        self.refresh_view()

    def action_reset_progress(self) -> None:
        self.state.reset_progress()
        self.refresh_view()

    def action_cycle_title_style(self) -> None:
        self.state.cycle_title_style()
        self.refresh_view()

    def action_cycle_visual_style(self) -> None:
        self.state.cycle_visual_style()
        self.refresh_view()

    def action_toggle_title_updates(self) -> None:
        self.state.toggle_title_updates()
        self.refresh_view()

    def action_clear_progress(self) -> None:
        self.state.clear_progress()
        self.refresh_view()

    def action_decrease_progress(self) -> None:
        self.state.adjust_progress(-5)
        self.refresh_view()

    def action_increase_progress(self) -> None:
        self.state.adjust_progress(5)
        self.refresh_view()

    def action_quit_demo(self) -> None:
        self.state.status_message = "Quitting"
        cleanup_effects(self.state, self.effects)
        self.exit()

    def render_hero(self) -> Panel:
        accent = self.state.visual_style.accent
        muted = self.state.visual_style.muted
        content = Group(
            Text("GitHub Copilot CLI style progress demo", style=f"bold {accent}"),
            Text(
                "Now rendered with Textual while still emitting the real OSC 9;4 and OSC 2 terminal side effects.",
                style=muted,
            ),
        )
        return Panel(content, border_style=accent, title="Textual UI")

    def render_overview(self) -> Panel:
        palette = self.state.visual_style
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(style=f"bold {palette.accent}", ratio=1)
        table.add_column(style="white", ratio=2)
        table.add_row("Mode", f"{self.state.mode.label} — {self.state.mode.help_text}")
        table.add_row("Visual style", self.state.visual_style.value)
        table.add_row("Visible", "on" if self.state.visible else "off")
        table.add_row(
            "Progress",
            (
                f"{self.state.progress_value()}%"
                if self.state.mode.supports_percent
                else "n/a in indeterminate mode"
            ),
        )
        table.add_row("Auto-advance", "on" if self.state.auto_advance else "off")
        table.add_row("Title style", self.state.title_style.value)
        table.add_row("OSC title", "on" if self.state.update_title else "off")
        table.add_row("TTY support", "detected" if self.effects.supported else "not detected")
        return Panel(
            table,
            border_style=palette.panel,
            title="Live state",
            subtitle="Mode + metadata",
        )

    def render_progress_panel(self) -> Panel:
        palette = self.state.visual_style
        bar = self.build_bar(width=32)
        note = Text(
            "The panel below is an in-app preview. The real progress bar appears above the terminal in iTerm2.",
            style=palette.muted,
        )
        info = Text(
            (
                f"OSC state: {self.state.mode.osc_state}"
                if self.state.visible
                else "OSC state: cleared"
            ),
            style=palette.mode_color(self.state.mode),
        )
        return Panel(
            Group(bar, Text(""), info, note),
            border_style=palette.mode_color(self.state.mode),
            title="Progress preview",
            subtitle=self.state.mode.label,
        )

    def build_bar(self, width: int) -> Text:
        palette = self.state.visual_style
        mode_color = palette.mode_color(self.state.mode)
        bar = Text()

        if not self.state.visible:
            bar.append(" " * width, style=f"on {palette.track}")
            bar.append("  hidden", style=palette.muted)
            return bar

        if self.state.mode.supports_percent:
            filled = round(width * self.state.progress_value() / 100)
            bar.append("█" * filled, style=mode_color)
            bar.append("░" * (width - filled), style=palette.track)
            bar.append(
                f"  {self.state.progress_value():>3d}%",
                style=f"bold {mode_color}",
            )
            return bar

        segment = max(5, width // 5)
        offset = self.animation_frame % (width + segment) - segment
        for index in range(width):
            highlighted = offset <= index < offset + segment
            bar.append(
                "█" if highlighted else "░",
                style=mode_color if highlighted else palette.track,
            )
        bar.append("  indeterminate", style=f"bold {mode_color}")
        return bar

    def render_osc_panel(self) -> Panel:
        palette = self.state.visual_style
        table = Table.grid(expand=True, padding=(0, 1))
        table.add_column(style=f"bold {palette.accent}", ratio=1)
        table.add_column(style="white", ratio=2)
        table.add_row("OSC 9;4", repr(self.state.effect_sequence()))
        table.add_row(
            "OSC 2 title",
            self.state.title_text() if self.state.update_title else "disabled",
        )
        table.add_row(
            "Terminal support",
            "iTerm2 / Ghostty / Windows Terminal / ConEmu"
            if self.effects.supported
            else "No compatible TTY detected",
        )
        table.add_row(
            "Title stack",
            "push/pop active" if self.state.title_active else "idle",
        )
        return Panel(
            table,
            border_style=palette.panel,
            title="External terminal effects",
            subtitle="Real OSC output",
        )

    def render_help_panel(self) -> Panel:
        palette = self.state.visual_style
        help_table = Table.grid(expand=True, padding=(0, 1))
        help_table.add_column(style=f"bold {palette.accent}", ratio=1)
        help_table.add_column(style=palette.muted, ratio=2)
        entries = [
            ("1 2 3 4", "switch progress mode"),
            ("Left / Right", "adjust determinate percentage"),
            ("h / l", "vim-style percentage adjustment"),
            ("Space", "show or clear the external progress bar"),
            ("a", "toggle automatic progress movement"),
            ("s", "cycle terminal title format"),
            ("v", "cycle Textual color style"),
            ("t", "toggle OSC 2 title updates"),
            ("c", "clear progress and stop auto-advance"),
            ("q", "quit and restore terminal state"),
        ]
        for key, action in entries:
            help_table.add_row(key, action)
        return Panel(
            help_table,
            border_style=palette.panel,
            title="Keyboard controls",
            subtitle="Buttons are clickable too",
        )

    def render_status_panel(self) -> Panel:
        palette = self.state.visual_style
        content = Group(
            Text(self.state.status_message, style=f"bold {palette.accent}"),
            Text(
                f"Current title preview: {self.state.title_text()}",
                style=palette.muted,
            ),
        )
        return Panel(
            content,
            border_style=palette.mode_color(self.state.mode),
            title="Status",
        )


def main() -> None:
    args = parse_args()
    effects = TerminalEffects()
    state = DemoState(
        mode=get_mode(args.mode),
        title_style=get_title_style(args.style),
        visual_style=get_visual_style(args.visual_style),
        progress=max(0, min(100, args.percent)),
        visible=not args.hidden,
        update_title=not args.no_title,
    )

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("This demo needs an interactive TTY. Run it directly in iTerm2.")

    app = ProgressDemoApp(state, effects)
    try:
        app.run()
    finally:
        cleanup_effects(state, effects)
