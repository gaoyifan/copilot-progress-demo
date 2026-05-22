# copilot-progress-demo

This `uv` project recreates the terminal-top progress effect used by GitHub Copilot CLI.

It emits the same OSC `9;4` escape sequences that iTerm2 renders as a progress indicator, updates the terminal title with OSC `2`, and now uses **Textual** for a richer in-terminal control panel.

## Run

```bash
cd /Users/yifan/tmp/copilot-progress-demo
uv run copilot-progress-demo
```

You can also start with a specific UI palette:

```bash
uv run copilot-progress-demo --visual-style neon
```

## Keyboard controls

- `1`: indeterminate mode, matching the Copilot-style marquee
- `2`: success mode, green determinate progress
- `3`: warning mode, yellow determinate progress
- `4`: error mode, red determinate progress
- `Left` / `Right` or `h` / `l`: decrease or increase progress by 5
- `Space`: show or clear the progress indicator
- `a`: toggle automatic progress movement for determinate modes
- `r`: reset percentage to `0`
- `s`: cycle terminal title styles
- `v`: cycle Textual visual styles (`copilot`, `neon`, `mono`)
- `t`: toggle terminal title updates
- `c`: clear the progress indicator
- `q`: quit

## Notes

- Works best in iTerm2, which supports OSC `9;4`.
- The indeterminate mode uses `ESC ] 9 ; 4 ; 3 ; 0 BEL`, the same sequence used by Copilot CLI.
- The demo pushes and restores the terminal title, similar to Copilot CLI's title handling.
- The on-screen bar is a Textual preview; the real green/yellow/red effect is still rendered by your terminal emulator above the app.
