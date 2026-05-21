from __future__ import annotations

import argparse
import curses
import os
import sys
import time
from dataclasses import dataclass
from enum import Enum
from typing import TextIO

OSC_TITLE_PUSH = "\033[22;2t"
OSC_TITLE_POP = "\033[23;2t"
OSC_PROGRESS_CLEAR = "\033]9;4;0;0\a"
OSC_PROGRESS_INDETERMINATE = "\033]9;4;3;0\a"
KEEPALIVE_SECONDS = 5.0
AUTO_STEP_SECONDS = 0.08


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
            percent = f" {state.progress:>3d}%" if state.mode.supports_percent else ""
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
            f"{f' | progress={state.progress}%' if state.visible and state.mode.supports_percent else ''}"
        )


@dataclass
class DemoState:
    mode: ProgressMode
    title_style: TitleStyle
    progress: int
    visible: bool
    update_title: bool
    auto_advance: bool = False
    running: bool = True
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
        state = "enabled" if self.auto_advance else "disabled"
        self.status_message = f"Auto-advance {state}"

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

    def write(self, data: str, *, force: bool = True) -> None:
        if not self.supported:
            return
        if not data and not force:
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
    for mode in ProgressMode:
        if mode.label == label:
            return mode
    raise ValueError(f"Unknown mode: {label}")


def get_title_style(value: str) -> TitleStyle:
    for style in TitleStyle:
        if style.value == value:
            return style
    raise ValueError(f"Unknown title style: {value}")


def init_colors() -> dict[ProgressMode, int]:
    color_map: dict[ProgressMode, int] = {}
    if not curses.has_colors():
        return color_map

    curses.start_color()
    curses.use_default_colors()
    curses.init_pair(1, curses.COLOR_CYAN, -1)
    curses.init_pair(2, curses.COLOR_GREEN, -1)
    curses.init_pair(3, curses.COLOR_YELLOW, -1)
    curses.init_pair(4, curses.COLOR_RED, -1)

    color_map = {
        ProgressMode.INDETERMINATE: curses.color_pair(1) | curses.A_BOLD,
        ProgressMode.SUCCESS: curses.color_pair(2) | curses.A_BOLD,
        ProgressMode.WARNING: curses.color_pair(3) | curses.A_BOLD,
        ProgressMode.ERROR: curses.color_pair(4) | curses.A_BOLD,
    }
    return color_map


def safe_addstr(stdscr: curses.window, y: int, x: int, text: str, attr: int = 0) -> None:
    height, width = stdscr.getmaxyx()
    if y < 0 or y >= height or x >= width:
        return
    clipped = text[: max(0, width - x - 1)]
    try:
        stdscr.addstr(y, x, clipped, attr)
    except curses.error:
        pass


def cycle_title_style(current: TitleStyle) -> TitleStyle:
    styles = list(TitleStyle)
    return styles[(styles.index(current) + 1) % len(styles)]


def handle_keypress(key: int, state: DemoState) -> None:
    if key in (ord("q"), ord("Q")):
        state.running = False
        state.status_message = "Quitting"
        return

    if key in (ord("1"), ord("2"), ord("3"), ord("4")):
        mapping = {
            ord("1"): ProgressMode.INDETERMINATE,
            ord("2"): ProgressMode.SUCCESS,
            ord("3"): ProgressMode.WARNING,
            ord("4"): ProgressMode.ERROR,
        }
        state.set_mode(mapping[key])
        return

    if key == ord(" "):
        state.toggle_visible()
        return

    if key in (ord("h"), ord("H"), curses.KEY_LEFT, ord("-")):
        if state.mode.supports_percent:
            state.adjust_progress(-5)
        else:
            state.status_message = "Percent is not used in indeterminate mode"
        return

    if key in (ord("l"), ord("L"), curses.KEY_RIGHT, ord("+"), ord("=")):
        if state.mode.supports_percent:
            state.adjust_progress(5)
        else:
            state.status_message = "Percent is not used in indeterminate mode"
        return

    if key in (ord("a"), ord("A")):
        state.toggle_auto_advance()
        return

    if key in (ord("r"), ord("R")):
        state.reset_progress()
        return

    if key in (ord("s"), ord("S")):
        state.title_style = cycle_title_style(state.title_style)
        state.status_message = f"Title style switched to {state.title_style.value}"
        return

    if key in (ord("t"), ord("T")):
        state.update_title = not state.update_title
        state.status_message = "Title updates enabled" if state.update_title else "Title updates disabled"
        return

    if key in (ord("c"), ord("C")):
        state.visible = False
        state.auto_advance = False
        state.status_message = "Progress cleared"


def sync_effects(state: DemoState, effects: TerminalEffects, now: float) -> None:
    signature = (state.visible, state.mode, state.progress_value())
    should_refresh = signature != state.last_effect_signature or (now - state.last_effect_at) >= KEEPALIVE_SECONDS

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


def draw_screen(stdscr: curses.window, state: DemoState, effects: TerminalEffects, colors: dict[ProgressMode, int]) -> None:
    stdscr.erase()
    mode_attr = colors.get(state.mode, curses.A_BOLD)
    normal = curses.A_NORMAL
    dim = curses.A_DIM

    safe_addstr(stdscr, 0, 0, "Copilot terminal progress demo", curses.A_BOLD)
    safe_addstr(stdscr, 1, 0, "Recreates the OSC 9;4 progress effect used by Copilot CLI in iTerm2.", dim)

    safe_addstr(stdscr, 3, 0, "Mode:", curses.A_BOLD)
    safe_addstr(stdscr, 3, 8, f"{state.mode.label} ({state.mode.help_text})", mode_attr)

    safe_addstr(stdscr, 4, 0, "Visible:", curses.A_BOLD)
    safe_addstr(stdscr, 4, 9, "on" if state.visible else "off", mode_attr if state.visible else dim)

    safe_addstr(stdscr, 5, 0, "Progress:", curses.A_BOLD)
    progress_text = (
        f"{state.progress_value()}%"
        if state.mode.supports_percent
        else "n/a in indeterminate mode"
    )
    safe_addstr(stdscr, 5, 10, progress_text, normal)

    safe_addstr(stdscr, 6, 0, "Auto-advance:", curses.A_BOLD)
    safe_addstr(stdscr, 6, 14, "on" if state.auto_advance else "off", normal)

    safe_addstr(stdscr, 7, 0, "Title updates:", curses.A_BOLD)
    safe_addstr(stdscr, 7, 15, "on" if state.update_title else "off", normal)

    safe_addstr(stdscr, 8, 0, "Title style:", curses.A_BOLD)
    safe_addstr(stdscr, 8, 13, state.title_style.value, normal)

    safe_addstr(stdscr, 9, 0, "TTY support:", curses.A_BOLD)
    support_text = "detected" if effects.supported else "not detected"
    safe_addstr(stdscr, 9, 13, support_text, normal if effects.supported else curses.A_BOLD)

    safe_addstr(stdscr, 11, 0, "Current OSC:", curses.A_BOLD)
    safe_addstr(stdscr, 12, 2, repr(state.effect_sequence()), dim)

    safe_addstr(stdscr, 14, 0, "Keybindings", curses.A_BOLD | curses.A_UNDERLINE)
    lines = [
        "1 indeterminate | 2 success | 3 warning | 4 error",
        "left/right or h/l change percent by 5",
        "space toggle progress | a toggle auto-advance | r reset percent",
        "s cycle title style | t toggle title updates | c clear | q quit",
    ]
    for offset, line in enumerate(lines, start=15):
        safe_addstr(stdscr, offset, 2, line, normal)

    safe_addstr(stdscr, 20, 0, "Status:", curses.A_BOLD)
    safe_addstr(stdscr, 20, 8, state.status_message, normal)

    stdscr.refresh()


def run_demo(stdscr: curses.window, state: DemoState, effects: TerminalEffects) -> None:
    colors = init_colors()
    try:
        curses.curs_set(0)
    except curses.error:
        pass

    stdscr.nodelay(True)
    stdscr.keypad(True)

    while state.running:
        now = time.monotonic()
        key = stdscr.getch()
        if key != -1:
            handle_keypress(key, state)

        if state.step_auto(now):
            state.status_message = f"Auto-advance: {state.progress}%"

        sync_effects(state, effects, now)
        draw_screen(stdscr, state, effects, colors)
        time.sleep(0.03)


def main() -> None:
    args = parse_args()
    effects = TerminalEffects()
    state = DemoState(
        mode=get_mode(args.mode),
        title_style=get_title_style(args.style),
        progress=max(0, min(100, args.percent)),
        visible=not args.hidden,
        update_title=not args.no_title,
    )

    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        raise SystemExit("This demo needs an interactive TTY. Run it directly in iTerm2.")

    try:
        curses.wrapper(run_demo, state, effects)
    finally:
        effects.clear_progress()
        if state.title_active:
            effects.pop_title()
