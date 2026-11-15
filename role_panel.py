"""Sidebar role assignment: Planner / Coder / Reviewer, each with a provider
selector, a model selector, a status dot and collapsible advanced options."""
import threading
import tkinter as tk

import customtkinter as ctk

import llm
import settings
import theme as T
from settings import ROLES, ROLE_LABELS

HINTS = {"planner": "cloud · thinking & planning", "coder": "local · writes code & runs tools",
         "reviewer": "optional · defaults to Planner"}
SAME_AS_PLANNER = "Same as Planner"
# (settings key, label, kind) — kind: float | int | text
ADV = [("temperature", "Temperature", float), ("max_tokens", "Max tokens", int),
       ("num_ctx", "num_ctx (Ollama)", int), ("timeout", "Timeout (s)", int),
       ("retries", "Retries", int)]


class RoleRow(ctk.CTkFrame):
    def __init__(self, master, role, panel):
        super().__init__(master, fg_color="transparent")
        self.role, self.panel, self.S = role, panel, settings.get()
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", padx=14, pady=(6, 0))
        ctk.CTkLabel(head, text=ROLE_LABELS[role], font=ctk.CTkFont(size=11, weight="bold"),
                     text_color="#8b949e").pack(side="left")
        self.dot = ctk.CTkLabel(head, text="●", width=16, font=ctk.CTkFont(size=13))
        self.dot.pack(side="right")
        ctk.CTkLabel(self, text=HINTS[role], font=ctk.CTkFont(size=10),
                     text_color=T.TEXT_TERT).pack(anchor="w", padx=14)

        self.prov_var = ctk.StringVar()
        self.prov_menu = ctk.CTkOptionMenu(
            self, variable=self.prov_var, values=[""], width=250, height=26,
            font=ctk.CTkFont(size=11), fg_color="#1f2937", button_color="#374151",
            button_hover_color="#4b5563", corner_radius=10, command=self._on_provider)
        self.prov_menu.pack(anchor="w", padx=14, pady=(2, 2))
        self.model_var = ctk.StringVar()
        self.model_box = ctk.CTkComboBox(
            self, variable=self.model_var, values=[""], width=250, height=26,
            font=ctk.CTkFont(size=11), fg_color="#1f2937", button_color="#374151",
            button_hover_color="#4b5563", border_color="#374151", corner_radius=10,
            command=lambda v: self._on_model())
        self.model_box.pack(anchor="w", padx=14, pady=(0, 2))
        self.model_box._entry.bind("<Return>", lambda e: self._on_model())
        self.model_box._entry.bind("<FocusOut>", lambda e: self._on_model())

        self.adv_btn = ctk.CTkButton(self, text="▸ Advanced", anchor="w", height=20, width=250,
                                     fg_color="transparent", hover_color="#1f2937",
                                     text_color="#6e7681", font=ctk.CTkFont(size=10),
                                     command=self._toggle_adv)
        self.adv_btn.pack(anchor="w", padx=10)
        self.adv = ctk.CTkFrame(self, fg_color="#16161a", corner_radius=8)
        self.adv_open = False
        self.entries = {}
        for i, (key, label, _) in enumerate(ADV):
            ctk.CTkLabel(self.adv, text=label, font=ctk.CTkFont(size=10),
                         text_color=T.TEXT_SEC).grid(row=i, column=0, sticky="w", padx=8, pady=1)
            e = ctk.CTkEntry(self.adv, width=80, height=22, font=ctk.CTkFont(size=10),
                             fg_color=T.BG_ELEV_2, border_color=T.BORDER)
            e.grid(row=i, column=1, padx=8, pady=1)
            e.bind("<FocusOut>", lambda ev: self._save_adv())
            e.bind("<Return>", lambda ev: self._save_adv())
            self.entries[key] = e
        self.fb_label = ctk.CTkLabel(self.adv, text="Fallback", font=ctk.CTkFont(size=10),
                                     text_color=T.TEXT_SEC)
        self.fb_label.grid(row=len(ADV), column=0, sticky="w", padx=8, pady=(4, 1))
        self.fb_prov_var = ctk.StringVar()
        self.fb_prov = ctk.CTkOptionMenu(self.adv, variable=self.fb_prov_var, values=["None"],
                                         width=130, height=22, font=ctk.CTkFont(size=10),
                                         fg_color="#1f2937", button_color="#374151",
                                         command=lambda v: self._on_fallback())
        self.fb_prov.grid(row=len(ADV), column=1, padx=8, pady=(4, 1))
        self.fb_model = ctk.CTkEntry(self.adv, width=130, height=22, font=ctk.CTkFont(size=10),
                                     fg_color=T.BG_ELEV_2, border_color=T.BORDER,
                                     placeholder_text="fallback model")
        self.fb_model.grid(row=len(ADV) + 1, column=1, padx=8, pady=(1, 6))
        self.fb_model.bind("<FocusOut>", lambda ev: self._on_fallback())
        self.fb_model.bind("<Return>", lambda ev: self._on_fallback())
        self.refresh()

    # -- reading state ---------------------------------------------------
    def _enabled_ids(self, keep=""):
        cfgs = llm.configs()
        ids = [pid for pid, c in cfgs.items() if c.enabled]
        if keep and keep in cfgs and keep not in ids:
            ids.append(keep)
        return ids, cfgs

    def refresh(self):
        r = self.S.role(self.role)
        ids, cfgs = self._enabled_ids(r["provider"])
        names = [cfgs[i].name for i in ids]
        self._name_to_id = {cfgs[i].name: i for i in ids}
        values = ([SAME_AS_PLANNER] if self.role == "reviewer" else []) + names
        self.prov_menu.configure(values=values)
        if self.role == "reviewer" and (r.get("use_planner") or not r.get("model")):
            self.prov_var.set(SAME_AS_PLANNER)
            self.model_box.configure(state="disabled")
            self.model_var.set("")
            pid = self.S.role("planner")["provider"]
        else:
            pid = r["provider"]
            self.prov_var.set(cfgs[pid].name if pid in cfgs else pid)
            self.model_box.configure(state="normal")
            models = llm.models_for(pid)
            if r["model"] and r["model"] not in models:
                models = [r["model"]] + models
            self.model_box.configure(values=models or [""])
            self.model_var.set(r["model"])
        self.dot.configure(text_color=llm.status_color(pid))
        for key, _, _ in ADV:
            v = r.get(key)
            self.entries[key].delete(0, "end")
            self.entries[key].insert(0, "" if v is None else str(v))
        fb_ids = ["None"] + [cfgs[i].name for i in ids]
        self.fb_prov.configure(values=fb_ids)
        self.fb_prov_var.set(cfgs[r["fallback_provider"]].name
                             if r.get("fallback_provider") in cfgs else "None")
        self.fb_model.delete(0, "end")
        self.fb_model.insert(0, r.get("fallback_model") or "")

    # -- user edits ------------------------------------------------------
    def _on_provider(self, name):
        if name == SAME_AS_PLANNER:
            self.S.set_role(self.role, use_planner=True)
        else:
            pid = self._name_to_id.get(name)
            if not pid:
                return
            cur = self.S.role(self.role)
            models = llm.models_for(pid)
            model = cur["model"] if pid == cur["provider"] else (models[0] if models else "")
            self.S.set_role(self.role, provider=pid, model=model, use_planner=False)
            if not models:
                self.panel.fetch_models_async(pid)
        self.panel.after_change()

    def _on_model(self):
        if self.prov_var.get() == SAME_AS_PLANNER:
            return
        m = self.model_var.get().strip()
        if m != self.S.role(self.role)["model"]:
            self.S.set_role(self.role, model=m, use_planner=False)
            self.panel.after_change()

    def _on_fallback(self):
        pid = self._name_to_id.get(self.fb_prov_var.get(), "")
        self.S.set_role(self.role, fallback_provider=pid,
                        fallback_model=self.fb_model.get().strip())

    def _save_adv(self):
        upd = {}
        for key, _, kind in ADV:
            txt = self.entries[key].get().strip()
            if not txt:
                upd[key] = None if key in ("temperature", "max_tokens") else self.S.role(self.role)[key]
                continue
            try:
                upd[key] = kind(txt)
            except ValueError:
                upd[key] = self.S.role(self.role)[key]
        self.S.set_role(self.role, **upd)
        self.panel.after_change(light=True)

    def _toggle_adv(self):
        self.adv_open = not self.adv_open
        if self.adv_open:
            self.adv.pack(anchor="w", padx=14, pady=(0, 4))
        else:
            self.adv.pack_forget()
        self.adv_btn.configure(text=("▾" if self.adv_open else "▸") + " Advanced")


class RolePanel(ctk.CTkFrame):
    def __init__(self, master, on_warn=None):
        super().__init__(master, fg_color="transparent")
        self.on_warn = on_warn           # callable(str) for non-blocking notices
        self.rows = {r: RoleRow(self, r, self) for r in ROLES}
        for row in self.rows.values():
            row.pack(fill="x")

    def refresh(self):
        for row in self.rows.values():
            row.refresh()

    def after_change(self, light=False):
        self.refresh()
        if self.on_warn:
            self.on_warn()

    def fetch_models_async(self, pid):
        def run():
            try:
                llm.fetch_models(pid)
            except Exception:
                pass
            try:
                self.after(0, self.refresh)
            except (RuntimeError, tk.TclError):
                pass
        threading.Thread(target=run, daemon=True).start()

    def probe_async(self):
        """Background connection test for each provider in use, then redraw dots."""
        pids = {settings.get().role(r)["provider"] for r in ROLES}
        pids.add(llm.resolve_role("reviewer")["provider"])

        def run():
            for pid in pids:
                try:
                    llm.test_connection(pid)
                    if not llm.models_for(pid) and llm.status.get(pid, ("",))[0] == "ok":
                        llm.fetch_models(pid)
                except Exception:
                    pass
            try:
                self.after(0, self.refresh)
            except (RuntimeError, tk.TclError):
                pass
        threading.Thread(target=run, daemon=True).start()
