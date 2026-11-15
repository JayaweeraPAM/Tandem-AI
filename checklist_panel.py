"""Live plan checklist shown beside the AI Agent Mode feed."""
import customtkinter as ctk

import theme as T

GLYPH = {"pending": ("○", None), "active": ("▸", T.BLUE), "done": ("✓", T.GREEN),
         "failed": ("✕", T.RED), "dropped": ("–", T.TEXT_TERT)}


class ChecklistPanel(ctk.CTkFrame):
    def __init__(self, master, width=270):
        super().__init__(master, fg_color=T.BG_ELEV, corner_radius=T.R_CARD,
                         border_width=1, border_color=T.BORDER, width=width)
        self.grid_propagate(False)
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 2))
        head.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(head, text="PLAN", anchor="w", text_color=T.TEXT_TERT,
                     font=ctk.CTkFont(family=T.ui_family(), size=10, weight="bold")
                     ).grid(row=0, column=0, sticky="w")
        self.count_lbl = ctk.CTkLabel(head, text="", text_color=T.TEXT_SEC,
                                      font=ctk.CTkFont(family=T.mono_family(), size=11))
        self.count_lbl.grid(row=0, column=1)
        self.sub_lbl = ctk.CTkLabel(self, text="", anchor="w", text_color=T.TEXT_TERT,
                                    font=ctk.CTkFont(family=T.ui_family(), size=10))
        self.sub_lbl.grid(row=0, column=0, sticky="sw", padx=12, pady=(0, 0))
        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent",
                                           scrollbar_button_color=T.BORDER_HI)
        self.body.grid(row=1, column=0, sticky="nsew", padx=4, pady=(22, 6))
        self.body.grid_columnconfigure(1, weight=1)
        self.rows = []
        self.clear()

    def clear(self):
        self._render([], "")
        self.count_lbl.configure(text="")
        self.sub_lbl.configure(text="No plan yet")

    def update_plan(self, snapshot, complexity=""):
        """snapshot: list of (id, title, status) taken on the worker thread."""
        live = [s for s in snapshot if s[2] != "dropped"]
        done = sum(1 for s in snapshot if s[2] == "done")
        self.count_lbl.configure(text=f"{done}/{len(live)}")
        self.sub_lbl.configure(text=f"{complexity} complexity" if complexity else "")
        self._render(snapshot, complexity)

    def _render(self, snapshot, _complexity):
        for w in self.body.winfo_children():
            w.destroy()
        for i, (sid, title, status) in enumerate(snapshot):
            glyph, colour = GLYPH.get(status, GLYPH["pending"])
            dim = status in ("dropped",)
            ctk.CTkLabel(self.body, text=glyph, width=18,
                         text_color=colour or T.TEXT_TERT,
                         font=ctk.CTkFont(family=T.ui_family(), size=13, weight="bold")
                         ).grid(row=i, column=0, sticky="nw", padx=(6, 4), pady=3)
            ctk.CTkLabel(self.body, text=title, anchor="w", justify="left", wraplength=205,
                         text_color=T.TEXT_TERT if dim else (T.TEXT if status == "active"
                                                              else T.TEXT_SEC),
                         font=ctk.CTkFont(family=T.ui_family(), size=11,
                                          weight="bold" if status == "active" else "normal",
                                          overstrike=dim)
                         ).grid(row=i, column=1, sticky="ew", padx=(0, 6), pady=3)
