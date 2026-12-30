# Hold a screen with a key

With **Working sessions** on, the clock plays your face, then a screen for each Claude Code session at work. Each
screen's corner shows its number: the face is 1, the sessions 2, 3 and so on. A key holds one of them on the clock at
once (its corner then says `HOLD`), and keeps to that session even when the loop's order changes; 0 brings the loop back
from the start.

TokenTV never watches the keyboard. It takes the number from this computer only, through `token-tv show N` or the
same request the script below sends. Any shortcut tool can do it.

## Windows: AutoHotkey

1. Install [AutoHotkey v2](https://www.autohotkey.com/).
2. Double-click [`token-tv-hotkeys.ahk`](token-tv-hotkeys.ahk). An **H** appears in the tray.
3. Press **Right Ctrl + Right Shift + 2**: the clock holds screen 2. **+ 0** brings the loop back.

To start it with Windows, put a shortcut to the script in the Startup folder (`Win+R`, `shell:startup`).

Other keys: change `Combo` at the top of the script (`^` Ctrl, `+` Shift, `!` Alt, `#` Win; `>` right side only, `<`
left side only), save, and double-click it again. With a config somewhere other than the one `token-tv start` uses,
change `LiveUrl` to its `state\live.url`.

A key that cannot do anything says why in a tooltip for two seconds: TokenTV not running, or no such screen.

## macOS: Shortcuts

Make a shortcut with a **Run Shell Script** action, `token-tv show 2` (with `npx token-tv` or the full path to
`token-tv` if it is not on the shell's `PATH`), and give it a keyboard shortcut in its details. One shortcut per
number.

## Linux

Bind `token-tv show 2` (and so on) to keys in your desktop's keyboard settings, or with `xbindkeys`:

```
"token-tv show 2"
  Control+Shift + 2
```

## Try it without a key

```
token-tv show 2
token-tv show 0
```
