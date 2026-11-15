"""One declarative registry of app actions. The menu bar, the Command Palette and the keyboard
shortcuts are all generated from it, so an action and its shortcut are defined exactly once.

Action: id, label, shortcut ("Ctrl+Shift+P", chords "Ctrl+K Ctrl+O"), handler(), enabled
(callable -> bool, or None = always) and `why` (shown when it is disabled). An action with no
handler MUST have a `why`; `Registry.problems()` reports violations (tests enforce it).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

SEP = "-"


@dataclass
class Action:
    id: str
    label: object                      # str, or a callable returning the label (dynamic items)
    shortcut: str = ""
    handler: Optional[Callable[[], None]] = None
    enabled: Optional[Callable[[], bool]] = None
    why: str = ""                      # reason shown when disabled / not implemented
    bind: bool = True                  # False: shortcut is only displayed (native widget handles it)

    def text(self) -> str:
        return self.label() if callable(self.label) else self.label

    def available(self) -> Tuple[bool, str]:
        if self.handler is None:
            return False, self.why or "not available"
        if self.enabled is not None:
            try:
                ok = bool(self.enabled())
            except Exception:
                ok = False
            return ok, ("" if ok else (self.why or "not available right now"))
        return True, ""


_KEYS = {"PageDown": "Next", "PageUp": "Prior", "Enter": "Return", "Esc": "Escape", ".": "period", "=": "equal", "-": "minus", "+": "plus",
         ",": "comma", "/": "slash", "[": "bracketleft", "]": "bracketright", "`": "grave"}


def tk_sequence(step: str) -> str:
    """'Ctrl+Shift+P' -> '<Control-Shift-P>'; 'Ctrl+K' -> '<Control-k>'."""
    parts = step.split("+") if not step.endswith("++") else step[:-2].split("+") + ["+"]
    mods, key = parts[:-1], parts[-1]
    out = []
    for m in mods:
        out.append({"Ctrl": "Control", "Alt": "Alt", "Shift": "Shift"}[m])
    k = _KEYS.get(key, key)
    if "Shift" in mods and k == "period":
        k = "greater"                  # Shift+. is the keysym 'greater' on Tk
    if len(k) == 1 and k.isalpha():
        k = k.upper() if "Shift" in mods else k.lower()
    return "<" + "-".join(out + [k]) + ">"


def normalize(shortcut: str) -> str:
    return " ".join(s.strip() for s in shortcut.split()) if shortcut else ""


class Registry:
    def __init__(self):
        self.actions: Dict[str, Action] = {}
        self.menus: Dict[str, list] = {}          # menu title -> [action id | SEP | (title, [ids])]
        self.mnemonics: Dict[str, str] = {}       # menu title -> letter for Alt+letter

    def add(self, action: Action) -> Action:
        if action.id in self.actions:
            raise ValueError(f"duplicate action id {action.id}")
        self.actions[action.id] = action
        return action

    def menu(self, title: str, items: list, mnemonic: str = "") -> None:
        self.menus[title] = items
        self.mnemonics[title] = (mnemonic or title[0]).lower()

    def get(self, aid: str) -> Action:
        return self.actions[aid]

    def run(self, aid: str) -> bool:
        a = self.actions.get(aid)
        if not a:
            return False
        ok, _ = a.available()
        if not ok:
            return False
        a.handler()
        return True

    def menu_ids(self, title: str) -> List[str]:
        out = []
        for it in self.menus.get(title, []):
            if isinstance(it, tuple):
                out += it[1]
            elif it != SEP:
                out.append(it)
        return out

    def palette(self) -> List[Action]:
        return sorted(self.actions.values(), key=lambda a: a.text().lower())

    def problems(self) -> List[str]:
        """Every menu entry exists; each action has a handler or a stated reason; shortcuts are unique."""
        out, seen = [], {}
        for title in self.menus:
            for aid in self.menu_ids(title):
                if aid not in self.actions:
                    out.append(f"menu {title}: unknown action {aid}")
        for a in self.actions.values():
            if a.handler is None and not a.why:
                out.append(f"{a.id}: no handler and no disabled reason")
            sc = normalize(a.shortcut)
            if sc:
                if sc in seen:
                    out.append(f"shortcut {sc} used by both {seen[sc]} and {a.id}")
                seen[sc] = a.id
                for step in sc.split():
                    try:
                        tk_sequence(step)
                    except Exception:
                        out.append(f"{a.id}: bad shortcut {step}")
        return out

    # ── keyboard ─────────────────────────────────────────────────────────────────
    def install_shortcuts(self, widget, on_blocked: Callable[[Action, str], None] = lambda a, why: None) -> None:
        """Bind every shortcut on `widget` (bind_all). Chords ('Ctrl+K Ctrl+O') use a one-step prefix."""
        prefixes: Dict[str, Dict[str, Action]] = {}
        state = {"prefix": None, "timer": None}

        def fire(a: Action):
            ok, why = a.available()
            if ok:
                a.handler()
            else:
                on_blocked(a, why)

        def clear():
            state["prefix"] = None

        for a in self.actions.values():
            sc = normalize(a.shortcut)
            if not sc or not a.bind:
                continue
            steps = sc.split()
            if len(steps) == 1:
                widget.bind_all(tk_sequence(steps[0]), lambda e, a=a: (fire(a), "break")[1])
            else:
                prefixes.setdefault(steps[0], {})[steps[1]] = a
        for first, second in prefixes.items():
            def start(e, first=first):
                state["prefix"] = first
                widget.after(1500, clear)
                return "break"
            widget.bind_all(tk_sequence(first), start)
            for step2, a in second.items():
                def second_step(e, first=first, a=a):
                    if state["prefix"] == first:
                        state["prefix"] = None
                        fire(a)
                        return "break"
                widget.bind_all(tk_sequence(step2), second_step, add="+")
