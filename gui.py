"""Desktop GUI for health-analyzer (Tkinter).

A simple wizard that wraps the same pipeline as the CLI:

    Home (file + API key + optional intake)
      -> Progress (parse + scrub, on a background thread)
      -> Privacy review (inspect / edit the de-identified data before sending)
      -> Analyzing (Anthropic API call, on a background thread)
      -> Report (view the result, open the saved file)

Everything runs locally; only the de-identified, user-approved data is sent to
the Anthropic API. Launch with:  python gui.py

Drag-and-drop is enabled automatically if the optional ``tkinterdnd2`` package
is installed; otherwise use the "Browse" button (click the drop zone).
"""

import json
import os
import queue
import threading
import tkinter as tk
import tkinter.font as tkfont
from tkinter import filedialog, messagebox, ttk

from dotenv import dotenv_values, set_key

import analyzer
import main as cli
import report
import scrubber

# Optional modern theme (Windows 11 / Fluent look).
try:
    import sv_ttk
except ImportError:  # pragma: no cover - optional dependency
    sv_ttk = None

# Optional drag-and-drop support.
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    _DND_ROOT = TkinterDnD.Tk
    _HAS_DND = True
except Exception:  # pragma: no cover - optional dependency
    _DND_ROOT = tk.Tk
    _HAS_DND = False

ENV_PATH = ".env"
PAD = 12


def _load_saved_key():
    """Return the API key stored in .env, or empty string."""
    if not os.path.isfile(ENV_PATH):
        return ""
    value = dotenv_values(ENV_PATH).get("ANTHROPIC_API_KEY", "") or ""
    return "" if value == "your_key_here" else value


class ScrollFrame(ttk.Frame):
    """A vertically scrollable frame. Put content in ``self.inner``."""

    def __init__(self, parent):
        super().__init__(parent)
        self._canvas = tk.Canvas(self, highlightthickness=0)
        vsb = ttk.Scrollbar(self, orient="vertical", command=self._canvas.yview)
        self.inner = ttk.Frame(self._canvas)
        self.inner.bind(
            "<Configure>",
            lambda _e: self._canvas.configure(scrollregion=self._canvas.bbox("all")),
        )
        self._win = self._canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self._canvas.bind(
            "<Configure>", lambda e: self._canvas.itemconfig(self._win, width=e.width)
        )
        self._canvas.configure(yscrollcommand=vsb.set)
        self._canvas.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        # Mouse-wheel scrolling while the pointer is over the canvas.
        self._canvas.bind("<Enter>", self._bind_wheel)
        self._canvas.bind("<Leave>", self._unbind_wheel)

    def _bind_wheel(self, _e):
        self._canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _e):
        self._canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event):
        self._canvas.yview_scroll(int(-event.delta / 120), "units")


class HealthAnalyzerGUI(_DND_ROOT):
    def __init__(self):
        super().__init__()
        self.title("Savory Health")
        self.geometry("820x680")
        self.minsize(720, 600)

        # Window / taskbar icon (optional — falls back to the default if missing).
        try:
            _ico = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "resources", "app.ico")
            if os.path.isfile(_ico):
                self.iconbitmap(default=_ico)
        except Exception:
            pass

        # Pipeline state carried across screens.
        self.file_path = tk.StringVar()
        self.api_key = tk.StringVar(value=_load_saved_key())
        self.remember_key = tk.BooleanVar(value=bool(_load_saved_key()))
        self.show_key = tk.BooleanVar(value=False)
        self.labs_only = tk.BooleanVar(value=False)
        self.model_id = tk.StringVar(value=analyzer.MODELS[0]["id"])
        self.sex = tk.StringVar(value="")
        self.age = tk.StringVar(value="")
        self._med_rows = []            # list of (frame, name, dose, freq) widgets
        self._intake_inputs = []       # widgets to enable/disable with "Labs only"
        self.kind = None               # "text" | "dict"
        self.payload = None            # scrubbed payload from the loader
        self.report_filename = None
        self.report_content = None

        # Worker-thread -> UI message queue.
        self._queue = queue.Queue()
        self.after(100, self._poll_queue)

        # Root container that screens are swapped into.
        self.container = ttk.Frame(self, padding=PAD)
        self.container.pack(fill="both", expand=True)

        self._build_styles()
        self.show_home()

    # ------------------------------------------------------------------ #
    # Infrastructure
    # ------------------------------------------------------------------ #
    # SavoryUI light palette — grayscale + green (#16a34a). See SavoryUI.md.
    BG = "#fafafa"        # app background
    SURFACE = "#ffffff"   # cards / inputs
    TEXT = "#18181b"
    MUTED = "#71717a"
    ACCENT = "#16a34a"
    ACCENT_HOVER = "#15803d"
    BORDER = "#e4e4e7"

    def _build_styles(self):
        c = self
        style = ttk.Style(self)

        # Modern native (Windows 11 / Fluent) widget rendering via sv-ttk when
        # installed; clam fallback so the app still runs without it.
        if sv_ttk is not None:
            sv_ttk.set_theme("light")
        else:
            try:
                style.theme_use("clam")
            except tk.TclError:
                pass

        # SavoryUI fonts when installed, graceful fallbacks otherwise.
        available = set(tkfont.families(self))

        def _family(*prefs, default="Segoe UI"):
            return next((p for p in prefs if p in available), default)

        self.UI_FONT = _family("Plus Jakarta Sans", "Segoe UI")
        self.HEAD_FONT = _family("Michroma", "Plus Jakarta Sans", "Segoe UI")
        self.MONO_FONT = _family("JetBrains Mono", "Consolas", default="Consolas")

        # Keep SavoryUI typography + green heading accent on top of the theme.
        style.configure(".", font=(self.UI_FONT, 10))
        style.configure("Title.TLabel", font=(self.HEAD_FONT, 18, "bold"), foreground=c.ACCENT)
        style.configure("Sub.TLabel", font=(self.UI_FONT, 10), foreground=c.MUTED)
        style.configure("Section.TLabel", font=(self.UI_FONT, 12, "bold"))
        style.configure("Drop.TLabel", font=(self.UI_FONT, 11), foreground=c.MUTED)

        # Blend the classic tk widgets (Text, Canvas) into the active theme.
        win_bg = style.lookup("TFrame", "background") or c.BG
        field_bg = style.lookup("TEntry", "fieldbackground") or c.SURFACE
        field_fg = style.lookup("TEntry", "foreground") or c.TEXT
        self.configure(bg=win_bg)
        self.option_add("*Canvas.background", win_bg)
        self.option_add("*Canvas.highlightThickness", 0)
        self.option_add("*Text.background", field_bg)
        self.option_add("*Text.foreground", field_fg)
        self.option_add("*Text.relief", "flat")
        self.option_add("*Text.borderWidth", 0)
        self.option_add("*Text.highlightThickness", 1)
        self.option_add("*Text.highlightColor", c.BORDER)
        self.option_add("*Text.highlightBackground", c.BORDER)
        self.option_add("*Text.padX", 8)
        self.option_add("*Text.padY", 6)
        self.option_add("*Text.insertBackground", field_fg)

    def _clear(self):
        for child in self.container.winfo_children():
            child.destroy()

    def _poll_queue(self):
        """Drain messages posted by worker threads and act on the UI thread."""
        try:
            while True:
                kind, data = self._queue.get_nowait()
                if kind == "status":
                    if hasattr(self, "_status_var"):
                        self._status_var.set(data)
                elif kind == "loaded":
                    self.kind, self.payload = data
                    self.show_review()
                elif kind == "report":
                    self.report_filename, self.report_content = data
                    self.show_report()
                elif kind == "error":
                    self._stop_progress()
                    messagebox.showerror("Error", data)
                    self.show_home()
        except queue.Empty:
            pass
        self.after(100, self._poll_queue)

    def _post(self, kind, data=None):
        self._queue.put((kind, data))

    def _stop_progress(self):
        if hasattr(self, "_progress") and self._progress.winfo_exists():
            self._progress.stop()

    # ------------------------------------------------------------------ #
    # Screen 1 — Home
    # ------------------------------------------------------------------ #
    def show_home(self):
        self._clear()
        self._med_rows = []
        self._intake_inputs = []
        self.text_widgets = {}

        ttk.Label(self.container, text="Savory Health", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            self.container,
            text="Analyze a de-identified medical record. Everything runs locally; "
            "only scrubbed data you approve is sent to Claude.",
            style="Sub.TLabel",
            wraplength=760,
        ).pack(anchor="w", pady=(0, PAD))

        # Scrollable body (the form is tall once intake is expanded).
        scroller = ScrollFrame(self.container)
        scroller.pack(fill="both", expand=True)
        body = scroller.inner

        # --- 1. File picker / drop zone ---
        ttk.Label(body, text="1. Choose your record file", style="Section.TLabel").pack(anchor="w")
        drop_hint = (
            "Drag a file here, or click to browse"
            if _HAS_DND
            else "Click to browse for a file"
        )
        self._drop = ttk.Label(
            body, text=drop_hint, style="Drop.TLabel", anchor="center",
            relief="solid", padding=18,
        )
        self._drop.pack(fill="x", pady=(4, 2))
        self._drop.bind("<Button-1>", lambda _e: self._browse())
        if _HAS_DND:
            self._drop.drop_target_register(DND_FILES)
            self._drop.dnd_bind("<<Drop>>", self._on_drop)
        self._file_label = ttk.Label(body, text="No file selected.", style="Sub.TLabel")
        self._file_label.pack(anchor="w", pady=(0, PAD))

        # --- 2. API key ---
        ttk.Label(body, text="2. Anthropic API key", style="Section.TLabel").pack(anchor="w")
        key_row = ttk.Frame(body)
        key_row.pack(fill="x", pady=4)
        self._key_entry = ttk.Entry(key_row, textvariable=self.api_key, show="*")
        self._key_entry.pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(
            key_row, text="Show", variable=self.show_key, command=self._toggle_key
        ).pack(side="left", padx=(8, 0))
        ttk.Checkbutton(
            body, text="Remember key in .env (stored locally only)", variable=self.remember_key
        ).pack(anchor="w", pady=(0, PAD))

        # --- 3. Model ---
        ttk.Label(body, text="3. Model", style="Section.TLabel").pack(anchor="w")
        names = [m["name"] for m in analyzer.MODELS]
        current_name = next(
            m["name"] for m in analyzer.MODELS if m["id"] == self.model_id.get()
        )
        self._model_combo = ttk.Combobox(
            body, values=names, state="readonly"
        )
        self._model_combo.set(current_name)
        self._model_combo.pack(fill="x", pady=4)
        self._model_desc = ttk.Label(body, text="", style="Sub.TLabel")
        self._model_desc.pack(anchor="w", pady=(0, PAD))
        self._model_combo.bind("<<ComboboxSelected>>", self._on_model_change)
        self._on_model_change()

        # --- 4. About you (optional) ---
        intake_header = ttk.Frame(body)
        intake_header.pack(fill="x")
        ttk.Label(
            intake_header, text="4. About you (optional)", style="Section.TLabel"
        ).pack(side="left")
        ttk.Checkbutton(
            intake_header,
            text="Labs only (skip these)",
            variable=self.labs_only,
            command=self._toggle_intake,
        ).pack(side="right")
        ttk.Label(
            body,
            text="Optional context. Your name, DOB, and address are never sent — "
            "but sex and age help interpret reference ranges.",
            style="Sub.TLabel",
            wraplength=760,
        ).pack(anchor="w", pady=(2, 6))

        self._intake_frame = ttk.Frame(body)
        self._intake_frame.pack(fill="both", expand=True)
        self._build_intake_fields()

        # --- Run (fixed at the bottom, outside the scroll area) ---
        run_row = ttk.Frame(self.container)
        run_row.pack(fill="x", pady=(PAD, 0))
        ttk.Button(
            run_row, text="Run analysis  →", style="Accent.TButton", command=self._on_run
        ).pack(side="right")

        self._toggle_intake()

    def _on_model_change(self, _event=None):
        name = self._model_combo.get()
        model = next((m for m in analyzer.MODELS if m["name"] == name), analyzer.MODELS[0])
        self.model_id.set(model["id"])
        self._model_desc.configure(text=model["desc"])

    def _build_intake_fields(self):
        f = self._intake_frame

        # Sex + age on one row.
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(0, 8))
        ttk.Label(row, text="Sex", style="Sub.TLabel").pack(side="left")
        sex_combo = ttk.Combobox(
            row, values=["", "Male", "Female"], textvariable=self.sex,
            state="readonly", width=10,
        )
        sex_combo.pack(side="left", padx=(6, 18))
        ttk.Label(row, text="Age", style="Sub.TLabel").pack(side="left")
        age_entry = ttk.Entry(row, textvariable=self.age, width=8)
        age_entry.pack(side="left", padx=(6, 0))
        self._intake_inputs += [sex_combo, age_entry]

        # Conditions.
        ttk.Label(f, text="Conditions/diagnoses you're aware of", style="Sub.TLabel").pack(anchor="w")
        cond = ttk.Entry(f)
        cond.pack(fill="x", pady=(0, 8))
        self.text_widgets["conditions"] = (cond, False)
        self._intake_inputs.append(cond)

        # Current medications — dynamic name / dose / frequency rows.
        ttk.Label(
            f, text="Current medications/supplements (overrides the record)",
            style="Sub.TLabel",
        ).pack(anchor="w")
        hdr = ttk.Frame(f)
        hdr.pack(fill="x")
        ttk.Label(hdr, text="Name", style="Sub.TLabel").pack(side="left", expand=True, fill="x")
        ttk.Label(hdr, text="Dose", style="Sub.TLabel", width=12).pack(side="left")
        ttk.Label(hdr, text="Frequency", style="Sub.TLabel", width=16).pack(side="left")
        ttk.Label(hdr, text="", width=4).pack(side="left")
        self._med_container = ttk.Frame(f)
        self._med_container.pack(fill="x")
        self._add_med_button = ttk.Button(f, text="+ Add medication", command=self._add_med_row)
        self._add_med_button.pack(anchor="w", pady=(4, 10))
        self._intake_inputs.append(self._add_med_button)
        self._add_med_row()  # start with one empty row

        # Free-text fields.
        for key, label in [
            ("current_feeling", "How are you feeling lately (energy, sleep, mood)?"),
            ("new_symptoms", "New symptoms or concerns since your last visit"),
            ("goals", "Your main health goals right now"),
        ]:
            ttk.Label(f, text=label, style="Sub.TLabel").pack(anchor="w")
            w = tk.Text(f, height=2, wrap="word")
            w.pack(fill="x", pady=(0, 8))
            self.text_widgets[key] = (w, True)
            self._intake_inputs.append(w)

    def _add_med_row(self, name="", dose="", freq=""):
        row = ttk.Frame(self._med_container)
        row.pack(fill="x", pady=2)
        ne = ttk.Entry(row)
        ne.insert(0, name)
        ne.pack(side="left", expand=True, fill="x")
        de = ttk.Entry(row, width=12)
        de.insert(0, dose)
        de.pack(side="left", padx=(4, 0))
        fe = ttk.Entry(row, width=16)
        fe.insert(0, freq)
        fe.pack(side="left", padx=(4, 0))
        rm = ttk.Button(row, text="✕", width=3, command=lambda: self._remove_med_row(row))
        rm.pack(side="left", padx=(4, 0))
        entry = (row, ne, de, fe, rm)
        self._med_rows.append(entry)
        self._intake_inputs += [ne, de, fe, rm]

    def _remove_med_row(self, row):
        for i, entry in enumerate(self._med_rows):
            if entry[0] is row:
                for w in entry[1:]:
                    if w in self._intake_inputs:
                        self._intake_inputs.remove(w)
                entry[0].destroy()
                self._med_rows.pop(i)
                break
        if not self._med_rows:  # always keep at least one row
            self._add_med_row()

    def _toggle_intake(self):
        state = "disabled" if self.labs_only.get() else "normal"
        for w in self._intake_inputs:
            try:
                # Comboboxes should return to "readonly", not plain "normal".
                if isinstance(w, ttk.Combobox) and state == "normal":
                    w.configure(state="readonly")
                else:
                    w.configure(state=state)
            except tk.TclError:
                pass

    def _toggle_key(self):
        self._key_entry.configure(show="" if self.show_key.get() else "*")

    def _browse(self):
        path = filedialog.askopenfilename(
            title="Select a medical record file",
            filetypes=[
                ("Medical records", "*.pdf *.xml *.json"),
                ("PDF", "*.pdf"),
                ("CCDA XML", "*.xml"),
                ("JSON", "*.json"),
                ("All files", "*.*"),
            ],
        )
        if path:
            self._set_file(path)

    def _on_drop(self, event):
        # tkinterdnd2 returns a brace-wrapped, possibly multi-file string.
        raw = event.data.strip()
        if raw.startswith("{") and raw.endswith("}"):
            raw = raw[1:-1]
        path = raw.split("} {")[0].strip()
        if path:
            self._set_file(path)

    def _set_file(self, path):
        self.file_path.set(path)
        self._file_label.configure(text=f"Selected: {os.path.basename(path)}")

    def _collect_intake(self):
        intake = {"sex": self.sex.get().strip(), "age": self.age.get().strip()}
        for key, (w, multiline) in self.text_widgets.items():
            intake[key] = w.get("1.0", "end").strip() if multiline else w.get().strip()
        # Current medications from the dynamic rows -> one line per medication.
        meds = []
        for _row, ne, de, fe, _rm in self._med_rows:
            name = ne.get().strip()
            if not name:
                continue
            parts = [name]
            if de.get().strip():
                parts.append(de.get().strip())
            if fe.get().strip():
                parts.append(fe.get().strip())
            meds.append(" | ".join(parts))
        intake["current_medications"] = "\n".join(f"- {m}" for m in meds)
        return intake

    def _on_run(self):
        path = self.file_path.get().strip()
        key = self.api_key.get().strip()
        if not path or not os.path.isfile(path):
            messagebox.showwarning("Missing file", "Please choose a record file first.")
            return
        if not key:
            messagebox.showwarning("Missing key", "Please enter your Anthropic API key.")
            return

        # Make the key available to analyzer (env var wins over .env).
        os.environ["ANTHROPIC_API_KEY"] = key
        if self.remember_key.get():
            try:
                if not os.path.isfile(ENV_PATH):
                    open(ENV_PATH, "a").close()
                set_key(ENV_PATH, "ANTHROPIC_API_KEY", key)
            except Exception:
                pass  # non-fatal; key is still set for this session

        self._intake = {} if self.labs_only.get() else self._collect_intake()
        self.show_progress("Parsing and scrubbing your record…")
        threading.Thread(target=self._worker_load, args=(path,), daemon=True).start()

    # ------------------------------------------------------------------ #
    # Screen 2 / 4 — Progress
    # ------------------------------------------------------------------ #
    def show_progress(self, message):
        self._clear()
        ttk.Label(self.container, text="Working…", style="Title.TLabel").pack(
            anchor="w", pady=(40, PAD)
        )
        self._status_var = tk.StringVar(value=message)
        ttk.Label(self.container, textvariable=self._status_var, style="Sub.TLabel").pack(
            anchor="w"
        )
        self._progress = ttk.Progressbar(self.container, mode="indeterminate")
        self._progress.pack(fill="x", pady=PAD)
        self._progress.start(12)

    def _worker_load(self, path):
        try:
            self._post("status", "Parsing the file…")
            kind, payload = cli._load(path)  # parse + 3-layer scrub
            self._post("status", "Done.")
            self._post("loaded", (kind, payload))
        except Exception as exc:
            self._post("error", str(exc))

    # ------------------------------------------------------------------ #
    # Screen 3 — Privacy review
    # ------------------------------------------------------------------ #
    def show_review(self):
        self._clear()
        self._stop_progress()
        ttk.Label(
            self.container, text="Privacy review — nothing sent yet", style="Title.TLabel"
        ).pack(anchor="w")

        display = (
            self.payload["scrubbed_text"]
            if self.kind == "text"
            else json.dumps(self.payload, indent=2)
        )
        n_redactions = display.count("[REDACTED]")
        ttk.Label(
            self.container,
            text=(
                f"This is exactly what will be sent to Claude ({n_redactions} "
                "[REDACTED] marker(s)). Read it over and edit or delete anything "
                "that should stay private. Your changes are used as-is."
            ),
            style="Sub.TLabel",
            wraplength=760,
        ).pack(anchor="w", pady=(0, PAD))

        self._review_text = tk.Text(self.container, wrap="word", undo=True)
        scroll = ttk.Scrollbar(self.container, command=self._review_text.yview)
        self._review_text.configure(yscrollcommand=scroll.set, font=(self.MONO_FONT, 10))
        self._review_text.insert("1.0", display)
        self._review_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")

        btns = ttk.Frame(self.container)
        btns.pack(side="bottom", fill="x", pady=(PAD, 0))
        ttk.Button(btns, text="← Cancel", command=self.show_home).pack(side="left")
        ttk.Button(
            btns, text="Send to Claude  →", style="Accent.TButton", command=self._on_send
        ).pack(side="right")

    def _on_send(self):
        edited = self._review_text.get("1.0", "end").strip()
        if self.kind == "dict":
            try:
                self.payload = json.loads(edited)
            except json.JSONDecodeError as exc:
                messagebox.showerror(
                    "Invalid JSON",
                    f"The edited data is no longer valid JSON:\n{exc}\n\nFix it and try again.",
                )
                return
        else:
            self.payload["scrubbed_text"] = edited

        self.show_progress("Sending to Claude and analyzing… this may take a moment.")
        threading.Thread(target=self._worker_analyze, daemon=True).start()

    def _worker_analyze(self):
        try:
            intake = {k: scrubber.scrub_text(v) for k, v in self._intake.items()} if self._intake else {}
            model = self.model_id.get()
            if self.kind == "text":
                analysis = analyzer.analyze_text(
                    self.payload["scrubbed_text"],
                    self.payload.get("age_bucket"),
                    intake,
                    labs_only=self.labs_only.get(),
                    model=model,
                )
            else:
                analysis = analyzer.analyze(
                    self.payload, intake, labs_only=self.labs_only.get(), model=model
                )
            filename, content = report.save_report(analysis)
            self._post("report", (filename, content))
        except Exception as exc:
            self._post("error", str(exc))

    # ------------------------------------------------------------------ #
    # Screen 5 — Report
    # ------------------------------------------------------------------ #
    def show_report(self):
        self._clear()
        self._stop_progress()
        ttk.Label(self.container, text="Your report", style="Title.TLabel").pack(anchor="w")
        ttk.Label(
            self.container,
            text=f"Saved to {self.report_filename}",
            style="Sub.TLabel",
        ).pack(anchor="w", pady=(0, PAD))

        text = tk.Text(self.container, wrap="word", borderwidth=0)
        scroll = ttk.Scrollbar(self.container, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        self._render_markdown(text, self.report_content)
        text.configure(state="disabled")
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="left", fill="y")

        btns = ttk.Frame(self.container)
        btns.pack(side="bottom", fill="x", pady=(PAD, 0))
        ttk.Button(btns, text="← New analysis", command=self.show_home).pack(side="left")
        ttk.Button(
            btns, text="Open report file", command=self._open_report
        ).pack(side="right")

    def _open_report(self):
        try:
            if hasattr(os, "startfile"):
                os.startfile(os.path.abspath(self.report_filename))  # noqa: S606
            else:
                import subprocess, sys

                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.Popen([opener, self.report_filename])
        except Exception as exc:
            messagebox.showinfo("Open file", f"Saved at:\n{os.path.abspath(self.report_filename)}\n\n({exc})")

    def _render_markdown(self, widget, md):
        """Lightweight markdown -> Text rendering (headers, bold, bullets, quotes)."""
        widget.tag_configure("h2", font=(self.UI_FONT, 14, "bold"), spacing1=10, spacing3=4)
        widget.tag_configure("h3", font=(self.UI_FONT, 12, "bold"), spacing1=8, spacing3=2)
        widget.tag_configure("bold", font=(self.UI_FONT, 10, "bold"))
        widget.tag_configure("normal", font=(self.UI_FONT, 10), spacing3=2)
        widget.tag_configure("quote", font=(self.UI_FONT, 9, "italic"), foreground=self.MUTED,
                             lmargin1=12, lmargin2=12)
        widget.tag_configure("bullet", font=(self.UI_FONT, 10), lmargin1=18, lmargin2=30)

        for line in md.splitlines():
            if line.startswith("## "):
                widget.insert("end", line[3:] + "\n", "h2")
            elif line.startswith("### "):
                widget.insert("end", line[4:] + "\n", "h3")
            elif line.startswith(">"):
                widget.insert("end", line.lstrip("> ").rstrip() + "\n", "quote")
            elif line.lstrip().startswith(("- ", "* ")):
                self._insert_inline(widget, "• " + line.lstrip()[2:] + "\n", "bullet")
            else:
                self._insert_inline(widget, line + "\n", "normal")

    def _insert_inline(self, widget, line, base_tag):
        """Insert a line, rendering **bold** spans."""
        parts = line.split("**")
        for i, part in enumerate(parts):
            tag = "bold" if i % 2 == 1 else base_tag
            widget.insert("end", part, tag)


def main():
    # Distinct taskbar identity so Windows shows our icon, not pythonw's.
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "savorydesigns.savoryhealth")
    except Exception:
        pass
    app = HealthAnalyzerGUI()
    app.mainloop()


if __name__ == "__main__":
    main()
