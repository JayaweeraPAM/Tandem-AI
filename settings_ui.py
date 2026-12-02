"""Settings window: Providers tab (one card per provider) + General tab."""
import threading
import webbrowser
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

import customtkinter as ctk
from PIL import Image

import llm
import redact
import secrets_store
import settings
import theme as T
from providers import ProviderError


SAFETY_FIELDS = [("max_steps", "Max steps total"),
                 ("max_planner_calls", "Max Planner calls"),
                 ("max_runtime_min", "Max runtime (minutes)"),
                 ("max_consecutive_failures", "Max consecutive failures (steps)")]


def _bg(widget, work, done):
    """Run work() off the UI thread, then done(result, error) on it."""
    def run():
        try:
            res, err = work(), None
        except ProviderError as e:
            res, err = None, e.message
        except Exception as e:
            res, err = None, str(e)
        err = redact.redact(err) if err else err
        try:
            widget.after(0, lambda: done(res, err))
        except (RuntimeError, tk.TclError):
            pass  # window closed meanwhile
    threading.Thread(target=run, daemon=True).start()


def _headers_to_text(h: dict) -> str:
    return "\n".join(f"{k}: {v}" for k, v in (h or {}).items())


def _text_to_headers(t: str) -> dict:
    out = {}
    for line in t.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            if k.strip():
                out[k.strip()] = v.strip()
    return out


class ProviderCard(ctk.CTkFrame):
    def __init__(self, master, cfg, on_change, on_remove=None):
        super().__init__(master, fg_color=T.BG_ELEV, corner_radius=12,
                         border_width=1, border_color=T.BORDER)
        self.pid, self.cfg, self.on_change = cfg.id, cfg, on_change
        self.S = settings.get()
        self.grid_columnconfigure(1, weight=1)

        # header: dot, name, enable switch
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, columnspan=3, sticky="ew", padx=12, pady=(10, 4))
        head.grid_columnconfigure(1, weight=1)
        self.dot = ctk.CTkLabel(head, text="●", font=ctk.CTkFont(size=16), width=18)
        self.dot.grid(row=0, column=0)
        tag = "local" if cfg.local else "cloud"
        ctk.CTkLabel(head, text=f"{cfg.name}", font=ctk.CTkFont(size=14, weight="bold"),
                     text_color=T.TEXT).grid(row=0, column=1, sticky="w", padx=6)
        ctk.CTkLabel(head, text=tag, text_color=T.TEXT_TERT,
                     font=ctk.CTkFont(size=11)).grid(row=0, column=2, padx=6)
        self.enabled = ctk.BooleanVar(value=cfg.enabled)
        ctk.CTkSwitch(head, text="", variable=self.enabled, width=40,
                      command=self._toggle).grid(row=0, column=3)
        if on_remove:
            ctk.CTkButton(head, text="Remove", width=64, height=24, fg_color=T.BG_ELEV_2,
                          hover_color=T.BG_HOVER, text_color=T.RED,
                          command=lambda: on_remove(cfg.id)).grid(row=0, column=4, padx=(8, 0))

        # base url
        ctk.CTkLabel(self, text="Base URL", text_color=T.TEXT_SEC,
                     font=ctk.CTkFont(size=11)).grid(row=1, column=0, sticky="w", padx=(12, 6))
        self.url = ctk.CTkEntry(self, fg_color=T.BG_ELEV_2, border_color=T.BORDER)
        self.url.insert(0, cfg.base_url)
        self.url.grid(row=1, column=1, columnspan=2, sticky="ew", padx=(0, 12), pady=2)
        self.url.bind("<FocusOut>", lambda e: self._save_url())

        # api key
        self.key_row = 2
        if cfg.needs_key or cfg.kind != "ollama":
            ctk.CTkLabel(self, text="API key", text_color=T.TEXT_SEC,
                         font=ctk.CTkFont(size=11)).grid(row=2, column=0, sticky="w", padx=(12, 6))
            self.key = ctk.CTkEntry(self, show="•", fg_color=T.BG_ELEV_2, border_color=T.BORDER,
                                    placeholder_text="stored in Windows Credential Manager"
                                    if not cfg.needs_key else "paste key, then Save")
            if secrets_store.has_key(cfg.id):
                self.key.insert(0, "•" * 12)       # placeholder only; real key never shown
                self._key_untouched = True
            else:
                self._key_untouched = False
            self.key.grid(row=2, column=1, sticky="ew", pady=2)
            self.key.bind("<Key>", lambda e: self._key_edit())
            btns = ctk.CTkFrame(self, fg_color="transparent")
            btns.grid(row=2, column=2, padx=(6, 12))
            self.show_btn = ctk.CTkButton(btns, text="Show", width=48, height=26,
                                          fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                                          command=self._toggle_show)
            self.show_btn.pack(side="left", padx=2)
            ctk.CTkButton(btns, text="Save", width=48, height=26, command=self._save_key
                          ).pack(side="left", padx=2)
            ctk.CTkButton(btns, text="Clear", width=48, height=26, fg_color=T.BG_ELEV_2,
                          hover_color=T.BG_HOVER, text_color=T.RED,
                          command=self._clear_key).pack(side="left", padx=2)
        else:
            self.key = None

        # custom headers (collapsible)
        self.hdr_toggle = ctk.CTkButton(self, text="▸ Custom headers", anchor="w", height=22,
                                        fg_color="transparent", hover_color=T.BG_HOVER,
                                        text_color=T.TEXT_SEC, command=self._toggle_headers)
        self.hdr_toggle.grid(row=3, column=0, columnspan=3, sticky="w", padx=8)
        self.hdr_box = ctk.CTkTextbox(self, height=56, fg_color=T.BG_ELEV_2,
                                      border_color=T.BORDER, border_width=1)
        self.hdr_box.insert("1.0", _headers_to_text(cfg.headers))
        self.hdr_box.bind("<FocusOut>", lambda e: self._save_headers())
        self._hdr_open = False

        # actions + result
        act = ctk.CTkFrame(self, fg_color="transparent")
        act.grid(row=5, column=0, columnspan=3, sticky="ew", padx=12, pady=(4, 10))
        self.test_btn = ctk.CTkButton(act, text="Test connection", width=120, height=28,
                                      command=self.test)
        self.test_btn.pack(side="left")
        self.fetch_btn = ctk.CTkButton(act, text="Fetch models", width=110, height=28,
                                       fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                                       command=self.fetch)
        self.fetch_btn.pack(side="left", padx=8)
        self.result = ctk.CTkLabel(act, text="", anchor="w", justify="left", wraplength=420,
                                   font=ctk.CTkFont(size=11), text_color=T.TEXT_SEC)
        self.result.pack(side="left", fill="x", expand=True, padx=4)
        self.models_lbl = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=560,
                                       font=ctk.CTkFont(size=10), text_color=T.TEXT_TERT)
        self.models_lbl.grid(row=6, column=0, columnspan=3, sticky="w", padx=12, pady=(0, 8))
        self.refresh_models_label()
        self.refresh_dot()

    # -- persistence -----------------------------------------------------
    def _save_url(self):
        self.S.set_provider(self.pid, base_url=self.url.get().strip())

    def _save_headers(self):
        self.S.set_provider(self.pid, headers=_text_to_headers(self.hdr_box.get("1.0", "end")))
        redact.refresh()

    def _toggle(self):
        self.S.set_provider(self.pid, enabled=bool(self.enabled.get()))
        self.refresh_dot()
        self.on_change()

    def _key_edit(self):
        if getattr(self, "_key_untouched", False):
            self.key.delete(0, "end")          # first keystroke replaces the placeholder
            self._key_untouched = False

    def _save_key(self):
        if getattr(self, "_key_untouched", False):
            return
        try:
            secrets_store.set_key(self.pid, self.key.get())
        except Exception as e:
            messagebox.showerror("Tandem AI", f"Could not save key: {e}")
            return
        self.key.delete(0, "end")
        if secrets_store.has_key(self.pid):
            self.key.insert(0, "•" * 12)
            self._key_untouched = True
        self.key.configure(show="•")
        self.show_btn.configure(text="Show")
        self.result.configure(text="Key saved to Credential Manager", text_color=T.TEXT_SEC)

    def _clear_key(self):
        secrets_store.delete_key(self.pid)
        self.key.delete(0, "end")
        self._key_untouched = False
        self.result.configure(text="Key removed", text_color=T.TEXT_SEC)
        llm.status.pop(self.pid, None)
        self.refresh_dot()
        self.on_change()

    def _toggle_show(self):
        if self.key.cget("show"):
            if getattr(self, "_key_untouched", False):
                self.key.delete(0, "end")
                self.key.insert(0, secrets_store.get_key(self.pid))
                self._key_untouched = False
            self.key.configure(show="")
            self.show_btn.configure(text="Hide")
        else:
            self.key.configure(show="•")
            self.show_btn.configure(text="Show")

    def _toggle_headers(self):
        self._hdr_open = not self._hdr_open
        if self._hdr_open:
            self.hdr_box.grid(row=4, column=0, columnspan=3, sticky="ew", padx=12, pady=2)
        else:
            self.hdr_box.grid_forget()
        self.hdr_toggle.configure(text=("▾" if self._hdr_open else "▸") + " Custom headers")

    # -- actions ---------------------------------------------------------
    def _commit(self):
        self._save_url()
        self._save_headers()
        if self.key is not None and not getattr(self, "_key_untouched", False) \
                and self.key.get().strip():
            self._save_key()

    def test(self):
        self._commit()
        self.test_btn.configure(state="disabled", text="Testing…")
        self.result.configure(text="", text_color=T.TEXT_SEC)

        def done(res, err):
            self.test_btn.configure(state="normal", text="Test connection")
            ok, ms, msg = res if res else (False, 0, err)
            self.result.configure(text=f"{'✓' if ok else '✗'} {msg}" + (f"  ·  {ms} ms" if ok else ""),
                                  text_color=T.GREEN if ok else T.RED)
            self.refresh_dot()
            self.on_change()
        _bg(self, lambda: llm.test_connection(self.pid), done)

    def fetch(self):
        self._commit()
        self.fetch_btn.configure(state="disabled", text="Fetching…")

        def done(models, err):
            self.fetch_btn.configure(state="normal", text="Fetch models")
            if err:
                self.result.configure(text=f"✗ {err}", text_color=T.RED)
            else:
                self.result.configure(text=f"✓ {len(models)} models cached", text_color=T.GREEN)
            self.refresh_models_label()
            self.refresh_dot()
            self.on_change()
        _bg(self, lambda: llm.fetch_models(self.pid), done)

    def refresh_models_label(self):
        m = llm.models_for(self.pid)
        if not m:
            self.models_lbl.configure(text="No models cached — press Fetch models")
        else:
            shown = ", ".join(m[:12]) + (f"  … +{len(m) - 12} more" if len(m) > 12 else "")
            self.models_lbl.configure(text=f"{len(m)} models: {shown}")

    def refresh_dot(self):
        self.dot.configure(text_color=llm.status_color(self.pid))


class SettingsWindow(ctk.CTkToplevel):
    def __init__(self, master, on_change=lambda: None):
        super().__init__(master)
        self.title("Tandem AI — Settings")
        self.geometry("760x780")
        self.configure(fg_color=T.BG_APP)
        self.on_change = on_change
        self.S = settings.get()
        self.transient(master)
        self.after(150, self.focus_force)

        tabs = ctk.CTkTabview(self, fg_color=T.BG_APP)
        tabs.pack(fill="both", expand=True, padx=10, pady=10)
        self.prov_tab = tabs.add("Providers")
        gen = tabs.add("General")
        design_tab = tabs.add("Design")
        images_tab = tabs.add("Images")

        top = ctk.CTkFrame(self.prov_tab, fg_color="transparent")
        top.pack(fill="x", pady=(0, 6))
        ctk.CTkLabel(top, text="Keys are stored in Windows Credential Manager, never in settings.json.",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11)).pack(side="left")
        ctk.CTkButton(top, text="+ Add custom provider", width=160, height=28,
                      command=self._add_custom).pack(side="right")
        self.scroll = ctk.CTkScrollableFrame(self.prov_tab, fg_color="transparent")
        self.scroll.pack(fill="both", expand=True)
        self.cards = {}
        self._rebuild()

        self._build_design_tab(design_tab)
        self._build_images_tab(images_tab)

        # General tab
        ctk.CTkLabel(gen, text="Ollama keep_alive", text_color=T.TEXT_SEC).pack(anchor="w", padx=12, pady=(14, 2))
        self.keep = ctk.CTkEntry(gen, width=120, fg_color=T.BG_ELEV_2)
        self.keep.insert(0, self.S.keep_alive)
        self.keep.pack(anchor="w", padx=12)
        self.keep.bind("<FocusOut>", lambda e: self._save_keep())
        ctk.CTkLabel(gen, text="How long Ollama keeps a model in memory after a call (e.g. 30m, 1h, -1 = forever).",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11)).pack(anchor="w", padx=12, pady=2)
        # Planner review cadence (Planner is also called on failures and milestones)
        ctk.CTkLabel(gen, text="Planner review every N clean steps (0 = only on failure, milestones and before the final check)", text_color=T.TEXT_SEC
                     ).pack(anchor="w", padx=12, pady=(18, 2))
        self.replan_n = ctk.CTkEntry(gen, width=80, fg_color=T.BG_ELEV_2)
        self.replan_n.insert(0, str(self.S.replan_every_n))
        self.replan_n.pack(anchor="w", padx=12)
        self.replan_n.bind("<FocusOut>", lambda e: self._save_replan_n())
        self.replan_n.bind("<Return>", lambda e: self._save_replan_n())
        ctk.CTkLabel(gen, text="The Planner also reviews the plan when a step fails after its retries "
                               "and at milestones (build passes, browser check passes).",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11), wraplength=620,
                     justify="left").pack(anchor="w", padx=12, pady=2)
        # Safety limits: the only ceilings on a run. When one is hit the run pauses and asks.
        ctk.CTkLabel(gen, text="Safety limits", text_color=T.TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=12, pady=(20, 0))
        ctk.CTkLabel(gen, text="When a limit is reached the run pauses and asks Continue / Stop. "
                               "The plan is never silently cut short.",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11), wraplength=620,
                     justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        grid = ctk.CTkFrame(gen, fg_color="transparent")
        grid.pack(anchor="w", padx=12)
        self.safety_entries = {}
        for i, (key, label) in enumerate(SAFETY_FIELDS):
            ctk.CTkLabel(grid, text=label, text_color=T.TEXT_SEC, anchor="w", width=240
                         ).grid(row=i, column=0, sticky="w", pady=2)
            e = ctk.CTkEntry(grid, width=80, fg_color=T.BG_ELEV_2)
            e.insert(0, f"{self.S.safety()[key]:g}")
            e.grid(row=i, column=1, padx=8, pady=2)
            e.bind("<FocusOut>", lambda ev, k=key: self._save_safety(k))
            e.bind("<Return>", lambda ev, k=key: self._save_safety(k))
            self.safety_entries[key] = e
        ctk.CTkButton(grid, text="Reset to defaults", width=130, height=26, fg_color=T.BG_ELEV_2,
                      hover_color=T.BG_HOVER, command=self._reset_safety
                      ).grid(row=len(SAFETY_FIELDS), column=0, sticky="w", pady=(8, 0))
        row = ctk.CTkFrame(gen, fg_color="transparent")
        row.pack(anchor="w", padx=12, pady=18)
        ctk.CTkButton(row, text="Export settings (no keys)", command=self._export).pack(side="left")
        ctk.CTkButton(row, text="Import settings", fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                      command=self._import).pack(side="left", padx=8)

    # ── Images tab ─────────────────────────────────────────────────────────
    def _build_images_tab(self, parent):
        import images
        import vision
        tab = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        tab.pack(fill="both", expand=True)
        self.images_tab = tab
        cfg = self.S.data.setdefault("images", {})
        ctk.CTkLabel(tab, text="Stock photo providers", text_color=T.TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=12, pady=(10, 0))
        ctk.CTkLabel(tab, text="Real photos for generated sites, fetched by the engine (never scraped) and tried in "
                               "the order below. Keys are stored in Windows Credential Manager, never in "
                               "settings.json. Openverse and Wikimedia Commons need no key at all; the others are "
                               "skipped until you save one. If every enabled provider fails, the engine draws "
                               "palette-coloured SVG art and says so in the report.",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11), wraplength=640,
                     justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        self.image_rows = {}
        for pid in images.ORDER:
            pol = images.POLICIES[pid]
            box = ctk.CTkFrame(tab, fg_color=T.BG_ELEV, corner_radius=8)
            box.pack(fill="x", padx=12, pady=4)
            top = ctk.CTkFrame(box, fg_color="transparent")
            top.pack(fill="x", padx=10, pady=(8, 2))
            var = ctk.BooleanVar(value=bool((cfg.get(pid) or {}).get("enabled", True)))
            ctk.CTkSwitch(top, text=pol.name, variable=var, width=170,
                          command=lambda p=pid, v=var: self._save_image_enabled(p, bool(v.get()))).pack(side="left")
            has = secrets_store.has_key(images.key_id(pid))
            key = None
            if pol.needs_key:
                key = ctk.CTkEntry(top, width=240, show="•", fg_color=T.BG_ELEV_2,
                                   placeholder_text="key saved" if has else "API key")
                key.pack(side="left", padx=8)
                status = ctk.CTkLabel(top, text="key saved" if has else "no key", text_color=T.TEXT_TERT,
                                      font=ctk.CTkFont(size=11))
                ctk.CTkButton(top, text="Save", width=60, height=26,
                              command=lambda p=pid, e=key, st=status: self._save_image_key(p, e, st)).pack(side="left")
            else:
                status = ctk.CTkLabel(top, text="no key needed", text_color=T.TEXT_TERT,
                                      font=ctk.CTkFont(size=11))
            ctk.CTkButton(top, text="Test", width=60, height=26, fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                          command=lambda p=pid, st=status: self._test_image_provider(p, st)).pack(side="left", padx=6)
            if pol.key_url:
                ctk.CTkButton(top, text="Get a key", width=80, height=26, fg_color="transparent",
                              hover_color=T.BG_HOVER, text_color=T.TEXT_SEC,
                              command=lambda u=pol.key_url: webbrowser.open(u)).pack(side="left")
            status.pack(side="left", padx=6)
            ctk.CTkLabel(box, text=pol.note, text_color=T.TEXT_SEC, font=ctk.CTkFont(size=11), wraplength=620,
                         justify="left").pack(anchor="w", padx=10, pady=(0, 2))
            ctk.CTkLabel(box, text=("Hotlinked from the provider (required by its terms)" if pol.hotlink else
                                    "Downloaded into images/ (the terms forbid permanent hotlinking or are silent)")
                         + f"; rate limit {pol.rate}; credit line added to the footer and ATTRIBUTION.md.",
                         text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11), wraplength=620,
                         justify="left").pack(anchor="w", padx=10, pady=(0, 8))
            self.image_rows[pid] = (var, key, status)
        ctk.CTkLabel(tab, text="Vision model (optional)", text_color=T.TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=12, pady=(14, 0))
        ctk.CTkLabel(tab, text="Picks between photo candidates, writes alt text and critiques screenshots after the "
                               "browser check. Leave empty to skip (the code design lint still runs).",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11), wraplength=640,
                     justify="left").pack(anchor="w", padx=12, pady=(0, 4))
        vc = vision.config()
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x", padx=12)
        self.vision_provider = ctk.CTkEntry(row, width=140, fg_color=T.BG_ELEV_2, placeholder_text="provider id")
        self.vision_model = ctk.CTkEntry(row, width=280, fg_color=T.BG_ELEV_2, placeholder_text="model name")
        if vc.get("provider"):
            self.vision_provider.insert(0, vc["provider"])
        if vc.get("model"):
            self.vision_model.insert(0, vc["model"])
        self.vision_provider.pack(side="left")
        self.vision_model.pack(side="left", padx=6)
        self.vision_status = ctk.CTkLabel(tab, text=("configured" if vision.configured() else vision.SKIPPED),
                                          text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11))
        ctk.CTkButton(row, text="Save", width=60, command=self._save_vision).pack(side="left")
        ctk.CTkButton(row, text="Test", width=60, fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                      command=self._test_vision).pack(side="left", padx=6)
        self.vision_status.pack(anchor="w", padx=12, pady=(4, 0))

    def _save_image_enabled(self, pid, on):
        self.S.data.setdefault("images", {}).setdefault(pid, {})["enabled"] = on
        self.S.save()

    def _save_image_key(self, pid, entry, status):
        import images
        k = entry.get().strip()
        if not k:
            secrets_store.delete_key(images.key_id(pid))
            status.configure(text="key removed")
            return
        secrets_store.set_key(images.key_id(pid), k)
        entry.delete(0, "end")
        entry.configure(placeholder_text="key saved")
        status.configure(text="key saved")

    def _bg_status(self, label, fn):
        label.configure(text="testing…")
        out = {}

        def work():
            try:
                out["t"] = fn()
            except Exception as e:
                out["t"] = f"failed: {str(e)[:120]}"

        th = threading.Thread(target=work, daemon=True)
        th.start()

        def poll():
            if th.is_alive():
                self.after(150, poll)
            else:
                label.configure(text=out.get("t", ""))
        self.after(150, poll)

    def _test_image_provider(self, pid, status):
        import images
        self._bg_status(status, lambda: images.test_provider(pid))

    def _save_vision(self):
        import vision
        self.S.data.setdefault("images", {})["vision"] = {"provider": self.vision_provider.get().strip(),
                                                           "model": self.vision_model.get().strip()}
        self.S.save()
        vision.forget_capability()          # a different model: probe it again rather than trusting the last one
        self.vision_status.configure(text="configured" if vision.configured() else vision.SKIPPED)

    def _test_vision(self):
        import vision
        self._save_vision()
        self._bg_status(self.vision_status, vision.test)

    # ── Design tab ─────────────────────────────────────────────────────────
    def _build_design_tab(self, parent):
        tab = ctk.CTkScrollableFrame(parent, fg_color="transparent")
        tab.pack(fill="both", expand=True)
        self.design_tab = tab
        D = self.S.design
        ctk.CTkLabel(tab, text="Design skill", text_color=T.TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=12, pady=(10, 0))
        ctk.CTkLabel(tab, text="A short design playbook (spacing, type, colour, accessibility, section "
                               "patterns, anti-patterns) added to the Planner and Coder prompts.",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11), wraplength=640,
                     justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        self.use_skill_var = ctk.BooleanVar(value=bool(D.get("use_skill", True)))
        ctk.CTkSwitch(tab, text="UI/UX Pro Max design intelligence (built in)", variable=self.use_skill_var,
                      command=lambda: self.S.set_design(use_skill=bool(self.use_skill_var.get()))
                      ).pack(anchor="w", padx=12, pady=4)
        ctk.CTkLabel(tab, text="Override file (optional; a .md file or a skill folder)",
                     text_color=T.TEXT_SEC).pack(anchor="w", padx=12, pady=(8, 2))
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(fill="x", padx=12)
        self.skill_path = ctk.CTkEntry(row, fg_color=T.BG_ELEV_2, width=420,
                                       placeholder_text="empty = use the bundled playbook")
        if D.get("skill_path"):
            self.skill_path.insert(0, D["skill_path"])
        self.skill_path.pack(side="left")
        self.skill_path.bind("<FocusOut>", lambda e: self._save_skill_path())
        self.skill_path.bind("<Return>", lambda e: self._save_skill_path())
        ctk.CTkButton(row, text="Browse\u2026", width=80, fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                      command=self._browse_skill).pack(side="left", padx=6)
        ctk.CTkButton(row, text="Reload", width=80, command=self.reload_skill).pack(side="left")
        self.skill_status = ctk.CTkLabel(tab, text="", text_color=T.TEXT_TERT, anchor="w",
                                         font=ctk.CTkFont(size=11), wraplength=640, justify="left")
        self.skill_status.pack(anchor="w", padx=12, pady=(4, 0))
        self.reload_skill()
        self._build_wallpaper_section(tab)
        self._build_reactbits_section(tab)

    # ── Wallpaper ──────────────────────────────────────────────────────────
    def _apply_wallpaper_live(self):
        app = self.master
        if hasattr(app, "apply_wallpaper"):
            app.apply_wallpaper()

    def _build_wallpaper_section(self, tab):
        import wallpaper
        from PIL import ImageTk
        self._wp_ImageTk = ImageTk
        ctk.CTkLabel(tab, text="Wallpaper", text_color=T.TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=12, pady=(18, 0))
        ctk.CTkLabel(tab, text="A blurred background behind glass panels. Changes apply live. Reduce effects uses "
                               "solid panels and skips the blur (for low-VRAM machines).",
                     text_color=T.TEXT_SEC, font=ctk.CTkFont(size=11), wraplength=640,
                     justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        top = ctk.CTkFrame(tab, fg_color="transparent")
        top.pack(fill="x", padx=12)
        self.wp_preview = ctk.CTkLabel(top, text="No wallpaper", width=200, height=112, corner_radius=8,
                                       fg_color=T.BG_ELEV_2, text_color=T.TEXT_SEC, font=ctk.CTkFont(size=11))
        self.wp_preview.pack(side="left")
        btns = ctk.CTkFrame(top, fg_color="transparent")
        btns.pack(side="left", padx=12, anchor="n")
        ctk.CTkButton(btns, text="Choose image…", width=130, height=28, command=self._wp_choose).pack(anchor="w")
        ctk.CTkButton(btns, text="Remove", width=130, height=28, fg_color=T.BG_ELEV_2, hover_color=T.BG_HOVER,
                      command=self._wp_remove).pack(anchor="w", pady=6)
        self.wp_status = ctk.CTkLabel(btns, text="", text_color=T.TEXT_SEC, font=ctk.CTkFont(size=11),
                                      wraplength=260, justify="left")
        self.wp_status.pack(anchor="w")
        pre = ctk.CTkFrame(tab, fg_color="transparent")
        pre.pack(fill="x", padx=12, pady=(8, 0))
        ctk.CTkLabel(pre, text="Presets", text_color=T.TEXT_SEC, font=ctk.CTkFont(size=11)).pack(side="left", padx=(0, 8))
        self._wp_thumbs = []
        for name in wallpaper.PRESETS:
            im = self._wp_ImageTk.PhotoImage(wallpaper.thumbnail({"preset": name, "blur": 0, "dim": 0}, (56, 32)))
            self._wp_thumbs.append(im)
            b = ctk.CTkButton(pre, text="", image=im, width=60, height=36, fg_color=T.BG_ELEV_2,
                              hover_color=T.BG_HOVER, corner_radius=6, border_width=1, border_color=T.BORDER,
                              command=lambda n=name: self._wp_preset(n))
            b.pack(side="left", padx=2)
        self.wp_sliders = {}
        grid = ctk.CTkFrame(tab, fg_color="transparent")
        grid.pack(fill="x", padx=12, pady=(10, 0))
        for i, (key, label, lo, hi, fmt) in enumerate((("blur", "Blur", 0, 40, "{:.0f}px"),
                                                       ("dim", "Dim", 0.0, 0.9, "{:.2f}"),
                                                       ("panel_alpha", "Panel opacity", 0.2, 0.9, "{:.2f}"),
                                                       ("panel_blur", "Panel blur", 0, 30, "{:.0f}px"))):
            ctk.CTkLabel(grid, text=label, text_color=T.TEXT_SEC, anchor="w", width=110,
                         font=ctk.CTkFont(size=11)).grid(row=i, column=0, sticky="w", pady=3)
            val = ctk.CTkLabel(grid, text="", text_color=T.TEXT, width=56, font=ctk.CTkFont(size=11))
            sl = ctk.CTkSlider(grid, from_=lo, to=hi, width=260, number_of_steps=int((hi - lo) * (100 if hi <= 1 else 1)),
                               command=lambda v, k=key: self._wp_slide(k, v))
            sl.grid(row=i, column=1, padx=8)
            val.grid(row=i, column=2, sticky="w")
            self.wp_sliders[key] = (sl, val, fmt)
        self.wp_reduce_var = ctk.BooleanVar(value=False)
        ctk.CTkSwitch(tab, text="Reduce effects (solid panels, no blur)", variable=self.wp_reduce_var,
                      command=lambda: self._wp_set(reduce_effects=bool(self.wp_reduce_var.get()))
                      ).pack(anchor="w", padx=12, pady=(8, 4))
        self._wp_job = None
        self._wp_refresh()

    def _wp_refresh(self):
        import wallpaper
        cfg = self.S.wallpaper()
        for key, (sl, val, fmt) in self.wp_sliders.items():
            sl.set(cfg[key])
            val.configure(text=fmt.format(cfg[key]))
        self.wp_reduce_var.set(cfg["reduce_effects"])
        th = wallpaper.thumbnail(cfg)
        if th is None:
            missing = bool(cfg["path"])
            if getattr(self, "_wp_blank", None) is None:
                self._wp_blank = self._wp_ImageTk.PhotoImage(Image.new("RGB", (1, 1), self._wp_bg()))
            self.wp_preview.configure(image=self._wp_blank,
                                      text="File missing: no wallpaper" if missing else "No wallpaper")
            self._wp_photo = None
        else:
            self._wp_photo = self._wp_ImageTk.PhotoImage(th)
            self.wp_preview.configure(image=self._wp_photo, text="")
        src = cfg["path"] and Path(cfg["path"]).name or (cfg["preset"] and f"preset: {cfg['preset']}") or ""
        self.wp_status.configure(text=src)

    @staticmethod
    def _wp_bg():
        h = T.BG_ELEV_2.lstrip("#")
        return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

    def _wp_set(self, **fields):
        self.S.set_wallpaper(**fields)
        self._wp_refresh()
        self._apply_wallpaper_live()

    def _wp_slide(self, key, v):
        """Sliders apply live but are throttled (re-rendering the blur is not free); the value is saved each time."""
        self.S.set_wallpaper(**{key: v})
        sl, val, fmt = self.wp_sliders[key]
        val.configure(text=fmt.format(self.S.wallpaper()[key]))
        if self._wp_job:
            self.after_cancel(self._wp_job)
        self._wp_job = self.after(120, self._wp_flush)

    def _wp_flush(self):
        self._wp_job = None
        self._wp_refresh_preview_only()
        self._apply_wallpaper_live()

    def _wp_refresh_preview_only(self):
        import wallpaper
        th = wallpaper.thumbnail(self.S.wallpaper())
        if th is not None:
            self._wp_photo = self._wp_ImageTk.PhotoImage(th)
            self.wp_preview.configure(image=self._wp_photo, text="")

    def _wp_choose(self):
        import wallpaper
        f = filedialog.askopenfilename(parent=self, title="Choose a wallpaper",
                                       filetypes=[("Images", "*.jpg *.jpeg *.png *.webp"), ("All files", "*.*")])
        if not f:
            return
        rev = self.S.wallpaper()["rev"] + 1                 # cache-bust: a new file name on every change
        try:
            stored = wallpaper.import_image(f, rev)
        except Exception as e:
            messagebox.showerror("Wallpaper", f"Could not use that image: {e}", parent=self)
            return
        self._wp_set(path=stored, preset="", rev=rev)

    def _wp_preset(self, name):
        self._wp_set(path="", preset=name, rev=self.S.wallpaper()["rev"] + 1)

    def _wp_remove(self):
        import wallpaper
        wallpaper.remove_stored()
        self._wp_set(path="", preset=wallpaper.NONE, rev=self.S.wallpaper()["rev"] + 1)

    def _build_reactbits_section(self, tab):
        import reactbits
        D = self.S.design
        ctk.CTkFrame(tab, height=1, fg_color=T.BORDER).pack(fill="x", padx=12, pady=14)
        ctk.CTkLabel(tab, text="React Bits components", text_color=T.TEXT,
                     font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w", padx=12)
        ctk.CTkLabel(tab, text="Animated React components the Planner can choose and the Coder installs "
                               "with a tool (never hand-written). Their source is downloaded on demand "
                               "from reactbits.dev into each project (MIT + Commons Clause), nothing is "
                               "bundled with Tandem AI. How many a plan may use depends on the tier "
                               "(Simple 0, Normal 3-5, Premium 6-10).",
                     text_color=T.TEXT_TERT, font=ctk.CTkFont(size=11), wraplength=640,
                     justify="left").pack(anchor="w", padx=12, pady=(0, 6))
        self.use_rb_var = ctk.BooleanVar(value=bool(D.get("use_reactbits", True)))
        ctk.CTkSwitch(tab, text="Use React Bits", variable=self.use_rb_var,
                      command=lambda: self.S.set_design(use_reactbits=bool(self.use_rb_var.get()))
                      ).pack(anchor="w", padx=12, pady=4)
        row = ctk.CTkFrame(tab, fg_color="transparent")
        row.pack(anchor="w", padx=12, pady=(6, 2))
        ctk.CTkLabel(row, text="Max heavy (WebGL) components per build", text_color=T.TEXT_SEC
                     ).pack(side="left")
        self.max_heavy = ctk.CTkEntry(row, width=60, fg_color=T.BG_ELEV_2)
        self.max_heavy.insert(0, str(D.get("max_heavy", 2)))
        self.max_heavy.pack(side="left", padx=8)
        self.max_heavy.bind("<FocusOut>", lambda e: self._save_max_heavy())
        self.max_heavy.bind("<Return>", lambda e: self._save_max_heavy())
        ctk.CTkLabel(tab, text="Components the Planner and Coder may use", text_color=T.TEXT_SEC
                     ).pack(anchor="w", padx=12, pady=(10, 2))
        bar = ctk.CTkFrame(tab, fg_color="transparent")
        bar.pack(anchor="w", padx=12)
        for label, fn in (("Enable all", lambda: self._set_components(lambda c: True)),
                          ("Disable heavy", lambda: self._set_components(lambda c: c["weight"] != "heavy")),
                          ("Disable all", lambda: self._set_components(lambda c: False))):
            ctk.CTkButton(bar, text=label, width=110, height=26, fg_color=T.BG_ELEV_2,
                          hover_color=T.BG_HOVER, command=fn).pack(side="left", padx=(0, 6))
        self.comp_vars = {}
        names = {"text": "Text animations", "background": "Backgrounds (WebGL, heavy)",
                 "component": "Components", "effect": "Cursor and scroll effects"}
        disabled = self.S.disabled_components()
        for cat, title in names.items():
            comps = [c for c in reactbits.components() if c["category"] == cat]
            if not comps:
                continue
            ctk.CTkLabel(tab, text=title.upper(), text_color=T.TEXT_TERT,
                         font=ctk.CTkFont(size=10, weight="bold")).pack(anchor="w", padx=12, pady=(10, 2))
            for c in comps:
                var = ctk.BooleanVar(value=c["id"] not in disabled)
                self.comp_vars[c["id"]] = var
                ctk.CTkCheckBox(tab, text=f"{c['id']}  [{c['weight']}]   {c['use_when'][:70]}",
                                variable=var, command=self._save_components,
                                font=ctk.CTkFont(size=11), text_color=T.TEXT_SEC
                                ).pack(anchor="w", padx=18, pady=1)

    def _save_components(self):
        self.S.set_design(disabled_components=sorted(i for i, v in self.comp_vars.items() if not v.get()))

    def _set_components(self, keep):
        import reactbits
        by_id = {c["id"]: c for c in reactbits.components()}
        for i, v in self.comp_vars.items():
            v.set(bool(keep(by_id[i])))
        self._save_components()

    def _save_max_heavy(self):
        try:
            n = max(0, min(10, int(self.max_heavy.get().strip())))
        except ValueError:
            n = int(self.S.design.get("max_heavy", 2))
        self.S.set_design(max_heavy=n)
        self.max_heavy.delete(0, "end")
        self.max_heavy.insert(0, str(n))

    def _save_skill_path(self):
        self.S.set_design(skill_path=self.skill_path.get().strip())
        self.reload_skill()

    def _browse_skill(self):
        p = filedialog.askopenfilename(filetypes=[("Markdown", "*.md"), ("All files", "*.*")])
        if p:
            self.skill_path.delete(0, "end")
            self.skill_path.insert(0, p)
            self._save_skill_path()

    def reload_skill(self):
        """Re-read the playbook from disk and show where it came from."""
        import design_skill
        i = design_skill.reload()
        if i["source"] == "none":
            msg = "No design playbook found."
        else:
            msg = f"Loaded: {i['source']} \u00b7 {i['words']} words \u00b7 {i['path']}"
            if i["words"] > design_skill.SOFT_WORD_LIMIT:
                msg += f"  (over {design_skill.SOFT_WORD_LIMIT} words: may crowd a small local model)"
        if i.get("note"):
            msg += f"  [{i['note']}]"
        self.skill_status.configure(text=msg)

    def _save_safety(self, key):
        e = self.safety_entries[key]
        try:
            v = float(e.get().strip())
            if v <= 0:
                raise ValueError
            v = int(v) if v == int(v) else v
            self.S.data["safety"][key] = v
            self.S.save()
        except ValueError:
            pass                                   # keep the previous value
        e.delete(0, "end")
        e.insert(0, f"{self.S.safety()[key]:g}")

    def _reset_safety(self):
        self.S.data["safety"] = dict(settings.DEFAULT_SAFETY)
        self.S.save()
        for key, e in self.safety_entries.items():
            e.delete(0, "end")
            e.insert(0, f"{self.S.safety()[key]:g}")

    def _save_replan_n(self):
        try:
            n = max(0, int(self.replan_n.get().strip()))
        except ValueError:
            n = self.S.replan_every_n
        self.S.data["replan_every_n"] = n
        self.S.save()
        self.replan_n.delete(0, "end")
        self.replan_n.insert(0, str(n))

    def _save_keep(self):
        v = self.keep.get().strip()
        if v:
            self.S.data["ollama"]["keep_alive"] = v
            self.S.save()

    def _rebuild(self):
        for w in self.scroll.winfo_children():
            w.destroy()
        self.cards = {}
        for pid, cfg in llm.configs().items():
            card = ProviderCard(self.scroll, cfg, self.on_change,
                                on_remove=self._remove if not cfg.builtin else None)
            card.pack(fill="x", pady=5, padx=2)
            self.cards[pid] = card

    def _add_custom(self):
        dlg = ctk.CTkToplevel(self)
        dlg.title("Add custom provider")
        dlg.geometry("420x200")
        dlg.transient(self)
        dlg.after(100, dlg.grab_set)
        ctk.CTkLabel(dlg, text="Name").pack(anchor="w", padx=16, pady=(14, 2))
        name = ctk.CTkEntry(dlg)
        name.pack(fill="x", padx=16)
        ctk.CTkLabel(dlg, text="OpenAI-compatible base URL (ending in /v1)").pack(anchor="w", padx=16, pady=(8, 2))
        url = ctk.CTkEntry(dlg)
        url.insert(0, "https://")
        url.pack(fill="x", padx=16)

        def ok():
            if name.get().strip() and url.get().strip():
                self.S.add_custom(name.get().strip(), url.get().strip())
                dlg.destroy()
                self._rebuild()
                self.on_change()
        ctk.CTkButton(dlg, text="Add", command=ok).pack(pady=14)

    def _remove(self, pid):
        if messagebox.askyesno("Tandem AI", "Remove this provider and its saved key?"):
            self.S.remove_custom(pid)
            secrets_store.delete_key(pid)
            self._rebuild()
            self.on_change()

    def _export(self):
        p = filedialog.asksaveasfilename(defaultextension=".json", initialfile="tandem-settings.json")
        if p:
            self.S.export_to(p)

    def _import(self):
        p = filedialog.askopenfilename(filetypes=[("JSON", "*.json")])
        if p:
            try:
                self.S.import_from(p)
            except Exception as e:
                messagebox.showerror("Tandem AI", f"Import failed: {e}")
                return
            self._rebuild()
            self.on_change()
