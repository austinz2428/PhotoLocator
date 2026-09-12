"""
gui.py

Lightweight desktop GUI for the Photo Locator pipeline.
Requires: build_database.py and locate_photo.py in the same folder.

Usage:
    python gui.py
"""

import platform
import threading
import webbrowser
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk
from locate_photo import locate_photo, check_mapillary_has_pictures

# ── Palette ────────────────────────────────────────────────────────────────
BG          = "#f4f5f7"
CARD        = "#ffffff"
BORDER      = "#e0e2e7"
TXT         = "#1a1d21"
MUTED       = "#6b7280"
ACCENT      = "#2563eb"
ACCENT_DIM  = "#93b4f0"
SUCCESS     = "#16a34a"
WARN        = "#d97706"
ERROR_RED   = "#dc2626"
PREVIEW_W   = 480
PREVIEW_H   = 240
SCRIPT_DIR = Path(__file__).resolve().parent
MAPILLARY_DIR = SCRIPT_DIR / "data" / "mapillary"


def get_mapillary_image_count(folder=MAPILLARY_DIR) -> int:
    """Return the number of valid image files in the mapillary folder."""
    p = Path(folder)
    if not p.exists() or not p.is_dir():
        return 0
    valid_exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
    return sum(1 for f in p.iterdir() if f.is_file() and f.suffix.lower() in valid_exts)


class LocatorGUI:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Photo Locator")
        self.root.geometry("620x840")
        self.root.minsize(500, 560)
        self.root.resizable(True, True)
        self.root.configure(bg=BG)

        self.query_path      = ""
        self.database_path   = ""
        self.last_result_url = None
        self._photo_ref      = None   # ImageTk reference — must stay alive
        self._raw_preview_img = None  # Original PIL Image for responsive preview

        self._styles()
        self._build_scrollable_container()
        self._build()

        # Auto-fill database if one sits next to the script or in current directory
        default_db = SCRIPT_DIR / "database.json"
        if not default_db.exists():
            default_db = Path("database.json")
        if default_db.exists():
            self._set_db(str(default_db))

        self.refresh_mapillary_status()

    # ── ttk styles ─────────────────────────────────────────────────────────

    def _styles(self):
        s = ttk.Style()
        try:
            s.theme_use("clam")
        except tk.TclError:
            pass
        s.configure("Card.TFrame",  background=CARD)
        s.configure("BG.TFrame",    background=BG)
        s.configure("Thin.Horizontal.TProgressbar",
                    troughcolor="#e5e7eb", background=ACCENT, thickness=5)

    # ── Scrollable container ───────────────────────────────────────────────

    def _build_scrollable_container(self):
        self.container = tk.Frame(self.root, bg=BG)
        self.container.pack(fill="both", expand=True)

        self.canvas = tk.Canvas(self.container, bg=BG, highlightthickness=0, borderwidth=0)
        self.scrollbar = ttk.Scrollbar(self.container, orient="vertical", command=self.canvas.yview)

        self.content_frame = tk.Frame(self.canvas, bg=BG)
        self.canvas_window = self.canvas.create_window((0, 0), window=self.content_frame, anchor="nw")

        self.canvas.configure(yscrollcommand=self.scrollbar.set)

        self.scrollbar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        # Update scrollregion when content_frame size changes
        self.content_frame.bind("<Configure>", self._on_content_configure)
        # Stretch content_frame width to match canvas width when window is resized
        self.canvas.bind("<Configure>", self._on_canvas_configure)

        self._bind_mousewheel()

    def _on_content_configure(self, event=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas_configure(self, event):
        # Match content_frame width to canvas width so cards stretch smoothly
        self.canvas.itemconfig(self.canvas_window, width=event.width)

    def _bind_mousewheel(self):
        def _on_mousewheel(event):
            bbox = self.canvas.bbox("all")
            if bbox and (bbox[3] - bbox[1]) > self.canvas.winfo_height():
                if event.num == 4:
                    self.canvas.yview_scroll(-2, "units")
                elif event.num == 5:
                    self.canvas.yview_scroll(2, "units")
                elif hasattr(event, "delta") and event.delta:
                    if platform.system() == "Darwin":
                        # macOS trackpad / mouse
                        self.canvas.yview_scroll(int(-1 * event.delta), "units")
                    else:
                        # Windows / Linux
                        self.canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

        self.canvas.bind("<MouseWheel>", _on_mousewheel)
        self.content_frame.bind("<MouseWheel>", _on_mousewheel)
        self.canvas.bind("<Button-4>", _on_mousewheel)
        self.canvas.bind("<Button-5>", _on_mousewheel)
        self.root.bind_all("<MouseWheel>", _on_mousewheel)
        self.root.bind_all("<Button-4>", _on_mousewheel)
        self.root.bind_all("<Button-5>", _on_mousewheel)

    # ── helpers ────────────────────────────────────────────────────────────

    def _card(self, parent):
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="x", padx=20, pady=(0, 12))
        inner = tk.Frame(wrap, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        inner.pack(fill="both", expand=True)
        return inner

    def _section_label(self, parent, text):
        tk.Label(parent, text=text, font=("Segoe UI", 7, "bold"),
                 bg=CARD, fg=MUTED).pack(anchor="w", padx=16, pady=(12, 0))

    def _divider(self, parent):
        tk.Frame(parent, bg=BORDER, height=1).pack(fill="x", padx=16, pady=6)

    def _btn(self, parent, text, command, small=False):
        f = ("Segoe UI", 9) if small else ("Segoe UI", 10)
        return tk.Button(parent, text=text, command=command,
                         font=f, bg="#eef0f3", fg=TXT,
                         relief="flat", cursor="hand2",
                         activebackground="#dfe2e7",
                         padx=10, pady=4)

    # ── layout ─────────────────────────────────────────────────────────────

    def _build(self):
        # Header
        hdr = tk.Frame(self.content_frame, bg=BG)
        hdr.pack(fill="x", padx=20, pady=(18, 12))
        tk.Label(hdr, text="Photo Locator",
                 font=("Segoe UI", 20, "bold"), bg=BG, fg=TXT).pack(anchor="w")
        tk.Label(hdr, text="Visual Geolocation with SuperPoint + LightGlue",
                 font=("Segoe UI", 10), bg=BG, fg=MUTED).pack(anchor="w", pady=(2, 0))

        # ── Mapillary Status Banner ───────────────────────
        self.status_banner = tk.Frame(self.content_frame, bg="#e0f2fe", highlightbackground="#bae6fd", highlightthickness=1)
        self.status_banner.pack(fill="x", padx=20, pady=(0, 12))
        self.status_banner_lbl = tk.Label(
            self.status_banner,
            text="",
            font=("Segoe UI", 9),
            bg="#e0f2fe",
            fg="#0369a1",
            anchor="w",
            padx=12,
            pady=6,
        )
        self.status_banner_lbl.pack(side="left", fill="x", expand=True)
        self._btn(self.status_banner, "Refresh", self.refresh_mapillary_status, small=True).pack(side="right", padx=8, pady=4)

        # ── Database card ─────────────────────────────────
        db_card = self._card(self.content_frame)
        self._section_label(db_card, "DATABASE")
        db_row = tk.Frame(db_card, bg=CARD)
        db_row.pack(fill="x", padx=16, pady=(6, 12))
        self.db_label = tk.Label(db_row, text="No database selected",
                                 font=("Segoe UI", 10), bg=CARD, fg=MUTED, anchor="w")
        self.db_label.pack(side="left", fill="x", expand=True)
        self._btn(db_row, "Browse…", self.choose_database, small=True).pack(side="right")

        # ── Photo card ────────────────────────────────────
        photo_card = self._card(self.content_frame)
        self._section_label(photo_card, "PHOTO TO LOCATE")

        pick_row = tk.Frame(photo_card, bg=CARD)
        pick_row.pack(fill="x", padx=16, pady=(6, 8))
        self.photo_label = tk.Label(pick_row, text="No photo selected",
                                    font=("Segoe UI", 10), bg=CARD, fg=MUTED, anchor="w")
        self.photo_label.pack(side="left", fill="x", expand=True)
        self._btn(pick_row, "Choose Photo…", self.choose_photo, small=True).pack(side="right")

        # Preview box — resizes horizontally with the card
        self.preview_frame = tk.Frame(
            photo_card,
            height=PREVIEW_H,
            bg="#e9eaec",
            highlightbackground=BORDER, highlightthickness=1,
        )
        self.preview_frame.pack(fill="x", padx=16, pady=(0, 12))
        self.preview_frame.pack_propagate(False)
        self.preview_frame.bind("<Configure>", self._on_preview_resize)

        # Centered image label
        self.preview_img_label = tk.Label(
            self.preview_frame,
            text="Preview will appear here",
            font=("Segoe UI", 9), bg="#e9eaec", fg=MUTED,
        )
        self.preview_img_label.place(relx=0.5, rely=0.5, anchor="center")

        # ── Action card ───────────────────────────────────
        action_card = self._card(self.content_frame)
        action_inner = tk.Frame(action_card, bg=CARD)
        action_inner.pack(fill="x", padx=16, pady=12)

        opt_row = tk.Frame(action_inner, bg=CARD)
        opt_row.pack(fill="x")
        tk.Label(opt_row, text="Candidates to verify:",
                 font=("Segoe UI", 10), bg=CARD, fg=TXT).pack(side="left")
        self.candidates_var = tk.IntVar(value=5)
        tk.Spinbox(opt_row, from_=1, to=20, width=4,
                   textvariable=self.candidates_var,
                   font=("Segoe UI", 10)).pack(side="left", padx=(8, 0))

        self.locate_btn = tk.Button(
            action_inner, text="Locate This Photo",
            font=("Segoe UI", 11, "bold"),
            bg=ACCENT, fg="white", activebackground="#1d4ed8",
            relief="flat", cursor="hand2",
            padx=14, pady=9,
            command=self.run_locate,
        )
        self.locate_btn.pack(fill="x", pady=(12, 6))

        self.progress = ttk.Progressbar(action_inner, mode="indeterminate",
                                        style="Thin.Horizontal.TProgressbar")
        self.status_var = tk.StringVar(value="Ready.")
        self.status_lbl = tk.Label(action_inner, textvariable=self.status_var,
                                   font=("Segoe UI", 9), bg=CARD, fg=MUTED)
        self.status_lbl.pack(anchor="w")

        # ── Results card ──────────────────────────────────
        res_card = self._card(self.content_frame)
        self._section_label(res_card, "RESULT")
        self.result_frame = tk.Frame(res_card, bg=CARD)
        self.result_frame.pack(fill="x", padx=16, pady=(6, 0))
        tk.Label(self.result_frame, text="Run a search to see results here.",
                 font=("Segoe UI", 10), bg=CARD, fg=MUTED).pack(anchor="w", pady=12)

        self.map_btn = tk.Button(
            res_card, text="⟶  Open on Google Maps",
            font=("Segoe UI", 10, "bold"),
            bg="#eaf7ee", fg=SUCCESS, activebackground="#d7f0dd",
            relief="flat", cursor="hand2", padx=12, pady=7,
            state="disabled", command=self.open_map,
        )
        self.map_btn.pack(fill="x", padx=16, pady=(4, 14))

        # Bottom padding inside scrollable frame
        tk.Frame(self.content_frame, bg=BG, height=20).pack()

    # ── Status & Validation ────────────────────────────────────────────────

    def refresh_mapillary_status(self):
        """Check the number of pictures in data/mapillary and update the banner."""
        count = get_mapillary_image_count()
        if count == 0:
            self.status_banner.config(bg="#fef2f2", highlightbackground="#fecaca")
            self.status_banner_lbl.config(
                text="⚠️ Warning: No pictures in 'data/mapillary'. Add at least 1 picture to locate photos.",
                bg="#fef2f2", fg=ERROR_RED
            )
        else:
            self.status_banner.config(bg="#f0fdf4", highlightbackground="#bbf7d0")
            self.status_banner_lbl.config(
                text=f"✓ Reference photos available: {count} picture(s) in 'data/mapillary'",
                bg="#f0fdf4", fg="#15803d"
            )
        return count

    # ── Actions ────────────────────────────────────────────────────────────

    def _set_db(self, path: str):
        self.database_path = path
        self.db_label.config(text=Path(path).name, fg=TXT)

    def choose_database(self):
        path = filedialog.askopenfilename(
            title="Select database.json",
            filetypes=[("JSON files", "*.json")],
        )
        if path:
            self._set_db(path)

    def choose_photo(self):
        path = filedialog.askopenfilename(
            title="Select a photo",
            filetypes=[("Image files", "*.jpg *.jpeg *.png *.webp *.bmp")],
        )
        if path:
            self.query_path = path
            self.photo_label.config(text=Path(path).name, fg=TXT)
            self._show_preview(path)

    def _on_preview_resize(self, event=None):
        if self._raw_preview_img:
            self._render_scaled_preview()

    def _show_preview(self, path: str):
        try:
            self._raw_preview_img = Image.open(path).convert("RGB")
            self._render_scaled_preview()
        except Exception as exc:
            self.preview_img_label.config(image="", text=f"Could not load preview:\n{exc}")
            self._photo_ref = None
            self._raw_preview_img = None

    def _render_scaled_preview(self):
        if not self._raw_preview_img:
            return
        try:
            target_w = max(self.preview_frame.winfo_width() - 20, PREVIEW_W)
            target_h = PREVIEW_H

            img_w, img_h = self._raw_preview_img.size
            scale = min(target_w / img_w, target_h / img_h)
            new_w = max(1, int(img_w * scale))
            new_h = max(1, int(img_h * scale))

            resized = self._raw_preview_img.resize((new_w, new_h), Image.LANCZOS)
            tk_img = ImageTk.PhotoImage(resized)
            self._photo_ref = tk_img

            self.preview_img_label.config(image=tk_img, text="", bg="#e9eaec")
            self.preview_img_label.image = tk_img
            self.preview_img_label.place(relx=0.5, rely=0.5, anchor="center")
        except Exception:
            pass

    def run_locate(self):
        # 1. Verify at least one picture exists in the mapillary folder
        pic_count = self.refresh_mapillary_status()
        if pic_count < 1:
            messagebox.showerror(
                "No Reference Pictures",
                "Cannot proceed: The 'data/mapillary' folder contains 0 pictures.\n\n"
                "There must be at least one picture in 'data/mapillary' for Photo Locator to work.\n"
                "Please add photos to the folder or run main.py to collect some first."
            )
            return

        # 2. Verify query photo
        if not self.query_path or not Path(self.query_path).exists():
            messagebox.showerror("No photo", "Please choose a valid photo first.")
            return

        # 3. Verify database
        if not self.database_path or not Path(self.database_path).exists():
            messagebox.showerror("No database", "Please choose a valid database.json first.")
            return

        self.locate_btn.config(state="disabled", bg="#93b4f0")
        self.map_btn.config(state="disabled")
        self.last_result_url = None
        self._clear_results()
        self.status_var.set("Working… extracting features and verifying keypoints.")
        self.progress.pack(fill="x", pady=(0, 5), before=self.status_lbl)
        self.progress.start(10)

        threading.Thread(
            target=self._worker,
            args=(self.query_path, self.database_path, self.candidates_var.get()),
            daemon=True,
        ).start()

    def _worker(self, query, db, top_n):
        try:
            best = locate_photo(query, db, top_n=top_n, mapillary_dir=MAPILLARY_DIR)
            self.root.after(0, lambda: self._done(best, None))
        except Exception as exc:
            self.root.after(0, lambda: self._done(None, exc))

    def _done(self, best, error):
        self.progress.stop()
        self.progress.pack_forget()
        self.locate_btn.config(state="normal", bg=ACCENT)

        if error:
            self.status_var.set("Error.")
            messagebox.showerror("Error", str(error))
            return
        if best is None:
            self.status_var.set("No result — is your database empty?")
            return

        self.last_result_url = f"https://www.google.com/maps?q={best['lat']},{best['lon']}"
        self._render_results(best)
        self.status_var.set("Done.")
        self.map_btn.config(state="normal")

    def _clear_results(self):
        for w in self.result_frame.winfo_children():
            w.destroy()

    def _render_results(self, best):
        self._clear_results()
        low = best["keypoint_matches"] < 20
        badge_bg   = WARN if low else SUCCESS
        badge_text = "LOW CONFIDENCE" if low else "MATCH FOUND"

        tk.Label(self.result_frame, text=badge_text,
                 font=("Segoe UI", 8, "bold"), bg=badge_bg, fg="white",
                 padx=8, pady=3).pack(anchor="w", pady=(4, 10))

        rows = [
            ("Best match",        best["filename"]),
            ("Coordinates",       f"{best['lat']:.6f}, {best['lon']:.6f}"),
            ("Visual similarity", f"{best['similarity_score']:.3f}"),
            ("Keypoint matches",  str(best["keypoint_matches"])),
        ]
        for label, value in rows:
            row = tk.Frame(self.result_frame, bg=CARD)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=label, font=("Segoe UI", 9), bg=CARD, fg=MUTED,
                     width=18, anchor="w").pack(side="left")
            tk.Label(row, text=value, font=("Segoe UI", 10, "bold"), bg=CARD, fg=TXT,
                     anchor="w").pack(side="left")

        if low:
            tk.Label(self.result_frame,
                     text="Low keypoint count — result may not be accurate.\n"
                          "Try adding more reference photos to your database.",
                     font=("Segoe UI", 9), bg=CARD, fg=WARN,
                     justify="left", wraplength=460,
                     ).pack(anchor="w", pady=(10, 4))
        else:
            tk.Frame(self.result_frame, bg=CARD, height=8).pack()

    def open_map(self):
        if self.last_result_url:
            webbrowser.open(self.last_result_url)


if __name__ == "__main__":
    root = tk.Tk()
    LocatorGUI(root)
    root.mainloop()
