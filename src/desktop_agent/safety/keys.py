"""Key-name normalisation and the allow-list of keys the agent may press."""

from __future__ import annotations

_ALIASES = {
    "control": "ctrl",
    "ctl": "ctrl",
    "windows": "win",
    "meta": "win",
    "cmd": "win",
    "super": "win",
    "winleft": "win",
    "winright": "win",
    "return": "enter",
    "escape": "esc",
    "del": "delete",
    "ins": "insert",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "page_up": "pageup",
    "page_down": "pagedown",
    "arrowup": "up",
    "arrowdown": "down",
    "arrowleft": "left",
    "arrowright": "right",
    "spacebar": "space",
    "bksp": "backspace",
    "option": "alt",
    "menu": "alt",
}

_NAMED = {
    "enter",
    "esc",
    "tab",
    "space",
    "backspace",
    "delete",
    "insert",
    "home",
    "end",
    "pageup",
    "pagedown",
    "up",
    "down",
    "left",
    "right",
    "ctrl",
    "alt",
    "shift",
    "win",
    "capslock",
    "printscreen",
    "volumemute",
    "volumedown",
    "volumeup",
    "playpause",
}
_FUNCTION = {f"f{i}" for i in range(1, 13)}
_PUNCT = set("`-=[];',./\\")

ALLOWED_KEYS = _NAMED | _FUNCTION | _PUNCT | set("abcdefghijklmnopqrstuvwxyz0123456789")

MODIFIERS = {"ctrl", "alt", "shift", "win"}

# Combos the agent must never send: lock the PC, open Run/admin menus, task manager, secure attention.
BLOCKED_SHORTCUTS = [
    frozenset({"win", "r"}),
    frozenset({"win", "l"}),
    frozenset({"win", "x"}),
    frozenset({"win", "pause"}),
    frozenset({"ctrl", "alt", "delete"}),
    frozenset({"ctrl", "shift", "esc"}),
    frozenset({"ctrl", "alt", "esc"}),  # our own emergency stop must not be triggered by the agent
    frozenset({"ctrl", "alt", "p"}),
]


def normalize_key(key: str) -> str:
    k = key.strip().lower()
    return _ALIASES.get(k, k)


def is_allowed_key(key: str) -> bool:
    return normalize_key(key) in ALLOWED_KEYS


def is_blocked_shortcut(keys: list[str]) -> bool:
    keyset = frozenset(normalize_key(k) for k in keys)
    return any(blocked <= keyset for blocked in BLOCKED_SHORTCUTS)
