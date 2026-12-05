# src/gui/main_window.py
"""Tkinter front-end for the duplicate scanner."""

from __future__ import annotations

import logging
import os
import sys
import threading
from pathlib import Path
from queue import Empty, Queue
from typing import Callable, Dict, List, Optional, Tuple

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

SRC_DIR = Path(__file__).resolve().parent.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from core.database import VideoDatabase  # noqa: E402
from core.deleter import SafeDeleter  # noqa: E402
from core.grouper import group_duplicates  # noqa: E402
from core.quality_analyzer import VideoQualityAnalyzer, enrich_metadata  # noqa: E402
from core.scanner import ScanResult, VideoScanner  # noqa: E402
from version import APP_NAME, __version__  # noqa: E402

try:
    from PIL import Image, ImageTk

    PIL_AVAILABLE = True
except ImportError:  # pragma: no cover - Pillow is a declared dependency
    PIL_AVAILABLE = False

MAX_LOG_LINES = 500
# Groups whose durations differ by more than this are never auto-selected.
DURATION_SAFE_SECONDS = 2.0


class TextHandler(logging.Handler):
    """Forward log records to a Tk text widget via the main-thread queue."""

    def __init__(self, widget: tk.Text, post: Callable[[Callable], None]):
        super().__init__()
        self.widget = widget
        self.post = post

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
            level = record.levelname
            self.post(lambda: self._append(message, level))
        except Exception:  # noqa: BLE001 - logging must never raise
            pass

    def _append(self, message: str, level: str) -> None:
        try:
            self.widget.configure(state="normal")
            self.widget.insert(tk.END, message + "\n", level)
            line_count = int(self.widget.index("end-1c").split(".")[0])
            if line_count > MAX_LOG_LINES:
                self.widget.delete("1.0", f"{line_count - MAX_LOG_LINES}.0")
            self.widget.see(tk.END)
            self.widget.configure(state="disabled")
        except tk.TclError:
            pass


class MainWindow:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} {__version__}")
        self.root.geometry("1200x800")

        self.database = VideoDatabase()
        self.deleter = SafeDeleter()
        self.quality = VideoQualityAnalyzer()
        self.scanner: Optional[VideoScanner] = None

        self.groups: List[List[str]] = []
        self.pairs: List[Tuple[str, str, float]] = []
        self.all_pairs: List[Tuple[str, str, float]] = []
        self.item_paths: Dict[str, str] = {}
        self.group_items: Dict[str, List[str]] = {}
        self.group_checkbox_states: Dict[str, bool] = {}
        self.group_duration_safe: Dict[str, bool] = {}

        self.scan_thread: Optional[threading.Thread] = None
        self.thumbnail_thread: Optional[threading.Thread] = None
        self.database_thread: Optional[threading.Thread] = None
        self.is_closing = False
        self.ui_queue: Queue = Queue()

        self.setup_logging()
        self.setup_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.on_closing)
        self.root.after(100, self._pump_queue)

    # ------------------------------------------------------------------
    # Logging
    # ------------------------------------------------------------------
    def setup_logging(self) -> None:
        self.logger = logging.getLogger("VideoFinder")
        self.logger.setLevel(logging.DEBUG)
        self.logger.handlers.clear()
        self.log_formatter = logging.Formatter(
            "%(asctime)s - %(levelname)s - %(message)s", datefmt="%H:%M:%S"
        )

    def setup_text_logging(self) -> None:
        self.text_handler = TextHandler(self.log_text, self.post)
        self.text_handler.setFormatter(self.log_formatter)
        self.text_handler.setLevel(logging.INFO)
        self.logger.addHandler(self.text_handler)

        console = logging.StreamHandler()
        console.setFormatter(self.log_formatter)
        console.setLevel(logging.WARNING)
        self.logger.addHandler(console)

    # ------------------------------------------------------------------
    # Main-thread dispatch
    # ------------------------------------------------------------------
    def post(self, callback: Callable[[], None]) -> None:
        """Queue a UI update; safe to call from any thread."""
        if not self.is_closing:
            self.ui_queue.put(callback)

    def _pump_queue(self) -> None:
        try:
            while True:
                callback = self.ui_queue.get_nowait()
                try:
                    callback()
                except tk.TclError:
                    pass
                except Exception:  # noqa: BLE001 - one bad callback only
                    self.logger.exception("UI callback failed")
        except Empty:
            pass
        if not self.is_closing:
            self.root.after(100, self._pump_queue)

    def change_log_level(self, event=None) -> None:
        level_name = self.log_level_var.get()
        self.text_handler.setLevel(getattr(logging, level_name))
        self.logger.info("Log level changed to %s", level_name)

    def clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete(1.0, tk.END)
        self.log_text.configure(state="disabled")

    def save_log(self) -> None:
        filename = filedialog.asksaveasfilename(
            defaultextension=".log",
            filetypes=[("Log files", "*.log"), ("Text files", "*.txt")],
            title="Save Log File",
        )
        if not filename:
            return
        try:
            with open(filename, "w", encoding="utf-8") as handle:
                handle.write(self.log_text.get(1.0, tk.END))
            self.logger.info("Log saved to %s", filename)
        except OSError as exc:
            messagebox.showerror("Error", f"Failed to save log: {exc}")

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def setup_ui(self) -> None:
        container = ttk.Frame(self.root, padding="5")
        container.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        container.columnconfigure(0, weight=1)
        container.rowconfigure(0, weight=1)
        self.root.columnconfigure(0, weight=1)
        self.root.rowconfigure(0, weight=1)

        self.setup_main_tab(container)
        self.setup_text_logging()
        self.logger.info("Video Duplicate Finder started")

    def setup_main_tab(self, parent: ttk.Frame) -> None:
        main_frame = ttk.Frame(parent, padding="5")
        main_frame.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        main_frame.columnconfigure(0, weight=2)
        main_frame.columnconfigure(1, weight=1)
        main_frame.rowconfigure(0, weight=1)

        left = ttk.Frame(main_frame)
        left.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S), padx=(0, 5))
        left.columnconfigure(1, weight=1)
        left.rowconfigure(4, weight=2)
        left.rowconfigure(5, weight=1)

        right = ttk.LabelFrame(main_frame, text="Preview", padding="5")
        right.grid(row=0, column=1, sticky=(tk.W, tk.E, tk.N, tk.S))

        self._build_directory_row(left)
        self._build_settings(left)
        self._build_buttons(left)
        self._build_status(left)
        self._build_results(left)
        self._build_log(left)
        self.setup_preview_panel(right)

    def _build_directory_row(self, parent: ttk.Frame) -> None:
        frame = ttk.Frame(parent)
        frame.grid(row=0, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=5)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Scan Directory:").grid(row=0, column=0, sticky=tk.W)
        self.dir_var = tk.StringVar()
        ttk.Entry(frame, textvariable=self.dir_var, width=50).grid(
            row=0, column=1, padx=5, sticky=(tk.W, tk.E)
        )
        ttk.Button(frame, text="Browse", command=self.browse_directory).grid(
            row=0, column=2
        )

    def _build_settings(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="Settings", padding="5")
        frame.grid(row=1, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=5)
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="Similarity Threshold:").grid(row=0, column=0, sticky=tk.W)
        self.threshold_var = tk.DoubleVar(value=0.85)
        scale = ttk.Scale(
            frame,
            from_=0.60,
            to=0.99,
            variable=self.threshold_var,
            orient=tk.HORIZONTAL,
            command=self.update_threshold_label,
        )
        scale.grid(row=0, column=1, sticky=(tk.W, tk.E), padx=5)
        scale.bind("<ButtonRelease-1>", self.on_threshold_release)
        self.threshold_label = ttk.Label(frame, text="0.85")
        self.threshold_label.grid(row=0, column=2)

        self.use_cache_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            frame, text="Use cached hashes", variable=self.use_cache_var
        ).grid(row=1, column=0, columnspan=2, sticky=tk.W)

        self.library_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            frame,
            text="Compare with entire library (not just this folder)",
            variable=self.library_var,
        ).grid(row=1, column=2, columnspan=2, sticky=tk.W, padx=5)

        ttk.Label(frame, text="Worker threads:").grid(
            row=2, column=0, sticky=tk.W, pady=(5, 0)
        )
        max_workers = max(1, os.cpu_count() or 1)
        default_workers = min(4, max_workers)
        self.workers_var = tk.IntVar(value=default_workers)
        workers = ttk.Frame(frame)
        workers.grid(row=2, column=1, sticky=(tk.W, tk.E), padx=5, pady=(5, 0))
        workers.columnconfigure(0, weight=1)
        ttk.Scale(
            workers,
            from_=1,
            to=max_workers,
            variable=self.workers_var,
            orient=tk.HORIZONTAL,
            command=self.update_workers_label,
        ).grid(row=0, column=0, sticky=(tk.W, tk.E))
        self.workers_label = ttk.Label(workers, text=str(default_workers))
        self.workers_label.grid(row=0, column=1, padx=(5, 0))

    def _build_buttons(self, parent: ttk.Frame) -> None:
        frame = ttk.Frame(parent)
        frame.grid(row=2, column=0, columnspan=2, pady=10)

        self.scan_button = ttk.Button(frame, text="Start Scan", command=self.start_scan)
        self.scan_button.grid(row=0, column=0, padx=5)
        self.stop_button = ttk.Button(
            frame, text="Stop", command=self.stop_scan, state=tk.DISABLED
        )
        self.stop_button.grid(row=0, column=1, padx=5)
        ttk.Button(frame, text="Clear Cache", command=self.clear_cache).grid(
            row=0, column=2, padx=5
        )
        ttk.Button(
            frame, text="Generate Thumbnails", command=self.generate_thumbnails
        ).grid(row=0, column=3, padx=5)

        ttk.Button(frame, text="Compare Database", command=self.compare_database).grid(
            row=1, column=0, padx=5, pady=5
        )
        ttk.Button(frame, text="Database Stats", command=self.show_database_stats).grid(
            row=1, column=1, padx=5, pady=5
        )
        ttk.Button(frame, text="Clean Database", command=self.clean_database).grid(
            row=1, column=2, padx=5, pady=5
        )

        ttk.Button(frame, text="Select All Groups", command=self.select_all_groups).grid(
            row=2, column=0, padx=5, pady=5
        )
        ttk.Button(
            frame, text="Deselect All Groups", command=self.deselect_all_groups
        ).grid(row=2, column=1, padx=5, pady=5)

        self.action_buttons = [
            child for child in frame.winfo_children() if isinstance(child, ttk.Button)
        ]

    def _set_busy(self, busy: bool) -> None:
        """Disable background actions while a scan/comparison is running."""
        state = tk.DISABLED if busy else tk.NORMAL
        for button in self.action_buttons:
            if button is self.stop_button:
                continue
            button.config(state=state)

    def _build_status(self, parent: ttk.Frame) -> None:
        frame = ttk.Frame(parent)
        frame.grid(row=3, column=0, columnspan=2, sticky=(tk.W, tk.E), pady=5)
        frame.columnconfigure(0, weight=1)

        self.status_label = ttk.Label(frame, text="Ready")
        self.status_label.grid(row=0, column=0, sticky=tk.W)
        self.progress_var = tk.DoubleVar()
        ttk.Progressbar(frame, variable=self.progress_var, maximum=100).grid(
            row=1, column=0, sticky=(tk.W, tk.E), pady=5
        )

    def _build_results(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="Duplicate Groups", padding="5")
        frame.grid(
            row=4, column=0, columnspan=2, sticky=(tk.W, tk.E, tk.N, tk.S), pady=5
        )
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(0, weight=1)

        columns = (
            "select",
            "similarity",
            "quality",
            "resolution",
            "size",
            "duration",
            "recommendation",
        )
        self.results_tree = ttk.Treeview(
            frame, columns=columns, show="tree headings"
        )
        headings = {
            "#0": "Files",
            "select": "Auto-Delete",
            "similarity": "Similarity",
            "quality": "Quality",
            "resolution": "Resolution",
            "size": "Size",
            "duration": "Duration",
            "recommendation": "Recommendation",
        }
        for column, text in headings.items():
            self.results_tree.heading(column, text=text)

        widths = {
            "select": 80,
            "similarity": 75,
            "quality": 60,
            "resolution": 90,
            "size": 80,
            "duration": 80,
            "recommendation": 160,
        }
        for column, width in widths.items():
            self.results_tree.column(column, width=width)

        self.results_tree.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        self.results_tree.bind("<<TreeviewSelect>>", self.on_file_select)
        self.results_tree.bind("<Button-1>", self.on_tree_click)

        scrollbar = ttk.Scrollbar(
            frame, orient=tk.VERTICAL, command=self.results_tree.yview
        )
        scrollbar.grid(row=0, column=1, sticky=(tk.N, tk.S))
        self.results_tree.configure(yscrollcommand=scrollbar.set)

        self.results_tree.tag_configure("keep", foreground="green")
        self.results_tree.tag_configure("delete", foreground="red")
        self.results_tree.tag_configure(
            "same_duration", background="#e8f5e8", foreground="darkgreen"
        )
        self.results_tree.tag_configure(
            "different_duration", background="#fff3cd", foreground="darkorange"
        )

    def _build_log(self, parent: ttk.Frame) -> None:
        frame = ttk.LabelFrame(parent, text="Processing Log", padding="5")
        frame.grid(
            row=5, column=0, columnspan=2, sticky=(tk.W, tk.E, tk.N, tk.S), pady=5
        )
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        controls = ttk.Frame(frame)
        controls.grid(row=0, column=0, sticky=(tk.W, tk.E), pady=(0, 5))
        ttk.Label(controls, text="Log Level:").grid(row=0, column=0, padx=(0, 5))
        self.log_level_var = tk.StringVar(value="INFO")
        combo = ttk.Combobox(
            controls,
            textvariable=self.log_level_var,
            values=["DEBUG", "INFO", "WARNING", "ERROR"],
            width=10,
            state="readonly",
        )
        combo.grid(row=0, column=1, padx=5)
        combo.bind("<<ComboboxSelected>>", self.change_log_level)
        ttk.Button(controls, text="Clear Log", command=self.clear_log).grid(
            row=0, column=2, padx=5
        )
        ttk.Button(controls, text="Save Log", command=self.save_log).grid(
            row=0, column=3, padx=5
        )

        text_frame = ttk.Frame(frame)
        text_frame.grid(row=1, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        text_frame.columnconfigure(0, weight=1)
        text_frame.rowconfigure(0, weight=1)

        self.log_text = tk.Text(
            text_frame,
            wrap=tk.WORD,
            state="disabled",
            height=8,
            font=("Consolas", 9),
            bg="#f8f8f8",
            fg="#333333",
        )
        self.log_text.grid(row=0, column=0, sticky=(tk.W, tk.E, tk.N, tk.S))
        scrollbar = ttk.Scrollbar(
            text_frame, orient=tk.VERTICAL, command=self.log_text.yview
        )
        scrollbar.grid(row=0, column=1, sticky=(tk.N, tk.S))
        self.log_text.configure(yscrollcommand=scrollbar.set)

        self.log_text.tag_configure("DEBUG", foreground="#666666")
        self.log_text.tag_configure("INFO", foreground="#000000")
        self.log_text.tag_configure("WARNING", foreground="#ff8c00")
        self.log_text.tag_configure("ERROR", foreground="#dc143c")
        self.log_text.tag_configure(
            "CRITICAL", foreground="#8b0000", font=("Consolas", 9, "bold")
        )

    def setup_preview_panel(self, parent: ttk.Frame) -> None:
        self.thumbnail_label = ttk.Label(parent, text="Select a file to preview")
        self.thumbnail_label.grid(row=0, column=0, pady=10)

        quality_frame = ttk.LabelFrame(parent, text="Quality Comparison", padding="5")
        quality_frame.grid(row=1, column=0, sticky=(tk.W, tk.E), pady=5)

        self.file_path_var = tk.StringVar()
        self.file_size_var = tk.StringVar()
        self.file_resolution_var = tk.StringVar()
        self.file_duration_var = tk.StringVar()
        self.file_bitrate_var = tk.StringVar()
        self.quality_score_var = tk.StringVar()

        details = [
            ("Path:", self.file_path_var),
            ("Size:", self.file_size_var),
            ("Resolution:", self.file_resolution_var),
            ("Duration:", self.file_duration_var),
            ("Bitrate:", self.file_bitrate_var),
            ("Quality Score:", self.quality_score_var),
        ]
        for row, (label_text, variable) in enumerate(details):
            ttk.Label(quality_frame, text=label_text).grid(row=row, column=0, sticky=tk.W)
            ttk.Label(
                quality_frame,
                textvariable=variable,
                wraplength=250 if label_text == "Path:" else 0,
            ).grid(row=row, column=1, sticky=tk.W, padx=5)

        recommendation_frame = ttk.LabelFrame(
            parent, text="Recommendation", padding="5"
        )
        recommendation_frame.grid(row=2, column=0, sticky=(tk.W, tk.E), pady=5)
        recommendation_frame.columnconfigure(0, weight=1)
        self.recommendation_text = tk.Text(
            recommendation_frame, height=6, width=40, wrap=tk.WORD
        )
        self.recommendation_text.grid(row=0, column=0, sticky=(tk.W, tk.E))
        rec_scrollbar = ttk.Scrollbar(
            recommendation_frame,
            orient=tk.VERTICAL,
            command=self.recommendation_text.yview,
        )
        rec_scrollbar.grid(row=0, column=1, sticky=(tk.N, tk.S))
        self.recommendation_text.configure(yscrollcommand=rec_scrollbar.set)
        self.recommendation_text.tag_configure("header", font=("TkDefaultFont", 10, "bold"))
        self.recommendation_text.tag_configure("keep", foreground="green")
        self.recommendation_text.tag_configure("delete", foreground="red")

        actions = ttk.Frame(parent)
        actions.grid(row=3, column=0, pady=10)
        ttk.Button(actions, text="Compare Quality", command=self.compare_group_quality).grid(
            row=0, column=0, padx=5
        )
        ttk.Button(actions, text="Open File", command=self.open_selected_file).grid(
            row=0, column=1, padx=5
        )
        ttk.Button(actions, text="Delete File", command=self.delete_selected_file).grid(
            row=0, column=2, padx=5
        )
        ttk.Button(actions, text="Show in Explorer", command=self.show_in_explorer).grid(
            row=1, column=0, padx=5
        )
        ttk.Button(
            actions,
            text="Auto-Delete Lower Quality",
            command=self.auto_delete_lower_quality,
        ).grid(row=1, column=1, padx=5)
        ttk.Button(
            actions, text="Delete All Low Quality", command=self.delete_all_low_quality
        ).grid(row=1, column=2, padx=5)

        parent.columnconfigure(0, weight=1)

    # ------------------------------------------------------------------
    # Small helpers
    # ------------------------------------------------------------------
    def browse_directory(self) -> None:
        directory = filedialog.askdirectory()
        if directory:
            self.dir_var.set(directory)

    def update_threshold_label(self, value) -> None:
        self.threshold_label.config(text=f"{float(value):.2f}")

    def update_workers_label(self, value) -> None:
        self.workers_label.config(text=f"{int(float(value))}")

    def run(self) -> None:
        self.root.mainloop()

    def on_closing(self) -> None:
        self.is_closing = True
        if self.scanner:
            self.scanner.stop()
        for thread in (self.scan_thread, self.thumbnail_thread, self.database_thread):
            if thread and thread.is_alive():
                thread.join(timeout=2.0)
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------
    def start_scan(self) -> None:
        directory = self.dir_var.get()
        if not directory or not Path(directory).is_dir():
            messagebox.showerror("Error", "Please select a valid directory")
            return

        # Read Tk variables on the main thread; worker threads must not touch them.
        threshold = float(self.threshold_var.get())
        workers = int(self.workers_var.get())
        use_cache = bool(self.use_cache_var.get())
        compare_library = bool(self.library_var.get())
        self.logger.info(
            "Starting scan: %s (threshold %.2f, cache=%s, workers=%d, library=%s)",
            directory,
            threshold,
            use_cache,
            workers,
            compare_library,
        )
        self.scan_button.config(state=tk.DISABLED)
        self.stop_button.config(state=tk.NORMAL)
        self._set_busy(True)
        self.progress_var.set(0)
        self.status_label.config(text="Scanning...")
        self._reset_results()
        self.all_pairs = []

        self.scan_thread = threading.Thread(
            target=self._scan_directory,
            args=(directory, threshold, workers, use_cache, compare_library),
            daemon=True,
        )
        self.scan_thread.start()

    def _reset_results(self) -> None:
        for item in self.results_tree.get_children():
            self.results_tree.delete(item)
        self.groups = []
        self.pairs = []
        self.item_paths.clear()
        self.group_items.clear()
        self.group_checkbox_states.clear()
        self.group_duration_safe.clear()

    def _scan_directory(
        self,
        directory: str,
        threshold: float,
        workers: int,
        use_cache: bool,
        compare_library: bool = False,
    ) -> None:
        result: Optional[ScanResult] = None
        try:
            self.scanner = VideoScanner(
                similarity_threshold=threshold,
                progress_callback=self.update_progress,
                num_workers=workers,
                logger=self.logger,
                phase_callback=self.update_phase,
            )
            result = self.scanner.scan_directory(
                directory,
                use_cache=use_cache,
                compare_with_library=compare_library,
            )
        except Exception as exc:  # noqa: BLE001 - surface to the UI
            self.logger.exception("Scan failed")
            message = f"Scan failed: {exc}"
            self.post(lambda: messagebox.showerror("Error", message))
        finally:
            if not self.is_closing:
                self.post(lambda: self.scan_complete(result))

    def update_progress(self, current: int, total: int) -> None:
        progress = (current / total) * 100 if total else 0
        self.post(lambda: self.progress_var.set(progress))

    def update_phase(self, phase: str) -> None:
        labels = {
            "hashing": "Hashing videos...",
            "comparing": "Comparing signatures...",
        }
        text = labels.get(phase, phase)
        self.post(lambda: self.status_label.config(text=text))

    def scan_complete(self, result: Optional[ScanResult]) -> None:
        self._set_busy(False)
        self.scan_button.config(state=tk.NORMAL)
        self.stop_button.config(state=tk.DISABLED)
        self.progress_var.set(100)

        if result is None:
            self.status_label.config(text="Scan failed")
            return

        if result.stopped:
            self.status_label.config(
                text=f"Scan stopped after {result.hashed + result.cached} files"
            )
            self.logger.info("Scan stopped; partial results discarded")
            return

        self.set_results(result.candidates)
        self.status_label.config(
            text=(
                f"{len(self.groups)} groups / {len(self.pairs)} pairs | "
                f"{result.cached} cached, {result.hashed} hashed, "
                f"{result.library_files} library, {result.failed} failed | "
                f"{result.elapsed:.1f}s"
            )
        )
        self.logger.info(
            "Scan complete: %d groups, %.1fs",
            len(self.groups),
            result.elapsed,
        )

    def stop_scan(self) -> None:
        if self.scanner:
            self.scanner.stop()
        self.stop_button.config(state=tk.DISABLED)
        self.status_label.config(text="Stopping...")

    # ------------------------------------------------------------------
    # Results rendering
    # ------------------------------------------------------------------
    def set_results(self, candidates: List[Tuple[str, str, float]]) -> None:
        """Store every scored pair so the threshold can change without a rescan."""
        self.all_pairs = list(candidates)
        self.refresh_results()

    def refresh_results(self) -> None:
        threshold = float(self.threshold_var.get())
        pairs = [pair for pair in self.all_pairs if pair[2] >= threshold]
        self._render(pairs, threshold)

    def on_threshold_release(self, event=None) -> None:
        if not self.all_pairs:
            return
        self.refresh_results()
        self.logger.info(
            "Threshold %.2f applied to %d stored pairs (no rescan)",
            float(self.threshold_var.get()),
            len(self.all_pairs),
        )

    def _render(
        self, pairs: List[Tuple[str, str, float]], threshold: float
    ) -> None:
        self._reset_results()
        self.pairs = list(pairs)
        if not pairs:
            self.status_label.config(
                text=f"No pairs at or above {threshold:.2f}"
            )
            return

        paths = sorted({path for pair in pairs for path in pair[:2]})
        # Cached rows may predate the derived fields (pixel count, bitrate,
        # size in MB). Normalise here so the score and the columns never
        # depend on when a file was scanned.
        metadata_map = {
            path: enrich_metadata(raw)
            for path, raw in self.database.get_metadata_map(paths).items()
        }
        similarities = {
            tuple(sorted(pair[:2])): pair[2] for pair in pairs
        }

        def score(path: str) -> float:
            return self.quality.calculate_quality_score(metadata_map.get(path) or {})

        def rank(path: str) -> Tuple:
            """Ordering key: quality score first, then finer signals.

            The score saturates at 1.0 for many HD files, so ties are broken by
            pixel count, bitrate and size instead of by file name.
            """
            metadata = metadata_map.get(path) or {}
            return (
                score(path),
                int(metadata.get("pixel_count") or 0),
                float(metadata.get("bitrate_kbps") or 0),
                float(metadata.get("file_size_mb") or 0),
            )

        # The centre of each group is the best-quality copy, so every deletion
        # is backed by a direct comparison with the file that survives.
        groups = group_duplicates(pairs, threshold, rank)
        self.groups = groups
        if not groups:
            self.status_label.config(text=f"No groups at or above {threshold:.2f}")
            return

        for index, group in enumerate(groups, 1):
            file_data = []
            for path in group:
                metadata = metadata_map.get(path) or {}
                file_data.append(
                    {
                        "path": path,
                        "metadata": metadata,
                        "score": score(path),
                        "rank": rank(path),
                    }
                )
            file_data.sort(key=lambda item: item["rank"], reverse=True)

            durations = [item["metadata"].get("duration", 0) or 0 for item in file_data]
            duration_gap = max(durations) - min(durations) if durations else 0.0
            safe = duration_gap <= DURATION_SAFE_SECONDS
            tag = "same_duration" if safe else "different_duration"
            duration_note = (
                "same duration" if safe else f"duration differs by {duration_gap:.1f}s"
            )
            saved_mb = sum(
                item["metadata"].get("file_size_mb", 0) for item in file_data[1:]
            )

            centre = file_data[0]["path"]
            group_scores = [
                similarities[tuple(sorted((centre, item["path"])))]
                for item in file_data[1:]
                if tuple(sorted((centre, item["path"]))) in similarities
            ]
            similarity_text = (
                f"{min(group_scores):.2f}-{max(group_scores):.2f}"
                if group_scores
                else "-"
            )

            group_item = self.results_tree.insert(
                "",
                "end",
                text=(
                    f"Group {index} ({len(group)} files) - {saved_mb:.1f} MB - "
                    f"{duration_note}"
                ),
                values=(
                    "☑" if safe else "☐",
                    similarity_text,
                    "",
                    "",
                    "",
                    "",
                    f"Keep 1, delete {len(group) - 1}",
                ),
                tags=(tag,),
                open=not safe,
            )
            self.group_items[group_item] = [item["path"] for item in file_data]
            self.group_checkbox_states[group_item] = safe
            self.group_duration_safe[group_item] = safe

            for position, item in enumerate(file_data):
                metadata = item["metadata"]
                keep = position == 0
                similarity = similarities.get(
                    tuple(sorted((centre, item["path"])))
                )
                child = self.results_tree.insert(
                    group_item,
                    "end",
                    text=Path(item["path"]).name,
                    values=(
                        "",
                        "-" if keep else f"{similarity:.3f}",
                        f"{item['score']:.2f}",
                        metadata.get("resolution", "?"),
                        f"{metadata.get('file_size_mb', 0):.1f} MB",
                        metadata.get("duration_formatted", "?"),
                        "KEEP (best quality)" if keep else "DELETE (lower quality)",
                    ),
                    tags=("keep" if keep else "delete",),
                )
                self.item_paths[child] = item["path"]

        self.status_label.config(
            text=(
                f"{len(groups)} groups / {len(pairs)} pairs at threshold "
                f"{threshold:.2f}"
            )
        )

    def _selected_path(self) -> Optional[str]:
        selection = self.results_tree.selection()
        if not selection:
            return None
        return self.item_paths.get(selection[0])

    def _group_of_selection(self) -> Optional[str]:
        selection = self.results_tree.selection()
        if not selection:
            return None
        item = selection[0]
        return self.results_tree.parent(item) or item

    def on_file_select(self, event=None) -> None:
        path = self._selected_path()
        if path:
            self.show_file_preview(path)

    def _metadata_for(self, path: str) -> Dict:
        metadata = self.database.get_metadata_map([path]).get(path)
        if metadata:
            return metadata
        return self.quality.get_video_metadata(path)

    def show_file_preview(self, file_path: str) -> None:
        metadata = self._metadata_for(file_path)
        self.file_path_var.set(file_path)
        self.file_size_var.set(f"{metadata.get('file_size_mb', 0):.1f} MB")
        self.file_resolution_var.set(metadata.get("resolution", "Unknown"))
        self.file_duration_var.set(metadata.get("duration_formatted", "Unknown"))
        self.file_bitrate_var.set(f"{metadata.get('bitrate_kbps', 0):.0f} kbps")
        self.quality_score_var.set(f"{self.quality.calculate_quality_score(metadata):.2f}")
        self.load_thumbnail(file_path)

    def load_thumbnail(self, file_path: str) -> None:
        thumbnail_path = self.database.get_file_thumbnail(file_path)
        if not thumbnail_path or not PIL_AVAILABLE:
            self.thumbnail_label.config(image="", text="No thumbnail available")
            self.thumbnail_label.image = None
            return
        try:
            image = Image.open(thumbnail_path)
            image = image.resize((200, 150), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(image)
            self.thumbnail_label.config(image=photo, text="")
            self.thumbnail_label.image = photo
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("Thumbnail preview failed: %s", exc)
            self.thumbnail_label.config(image="", text="Thumbnail error")
            self.thumbnail_label.image = None

    # ------------------------------------------------------------------
    # Quality comparison
    # ------------------------------------------------------------------
    def compare_group_quality(self) -> None:
        group_item = self._group_of_selection()
        if not group_item:
            messagebox.showwarning("No Selection", "Please select a duplicate group")
            return
        paths = self.group_items.get(group_item, [])
        if len(paths) < 2:
            messagebox.showwarning("Invalid Group", "Need at least 2 files")
            return

        metadata_map = self.database.get_metadata_map(paths)
        analysis = self.quality.analyze_duplicate_group(paths, metadata_map)
        recommendation = analysis["recommendation"]

        text = self.recommendation_text
        text.delete(1.0, tk.END)
        text.insert(tk.END, "QUALITY ANALYSIS\n", "header")
        text.insert(tk.END, "=" * 24 + "\n\n")
        text.insert(tk.END, "KEEP\n", "keep")
        best = recommendation["best_file"]
        text.insert(
            tk.END,
            f"  {Path(best['path']).name}\n"
            f"  score {best['quality_score']:.2f}, "
            f"{best['metadata'].get('resolution', '?')}, "
            f"{best['metadata'].get('file_size_mb', 0):.1f} MB\n\n",
        )
        text.insert(tk.END, "DELETE\n", "delete")
        for item in analysis["files"][1:]:
            text.insert(
                tk.END,
                f"  {Path(item['path']).name}\n"
                f"  score {item['quality_score']:.2f}, "
                f"{item['metadata'].get('resolution', '?')}, "
                f"{item['metadata'].get('file_size_mb', 0):.1f} MB\n",
            )
        text.insert(
            tk.END,
            f"\nSpace saved: {recommendation['space_saved_mb']:.1f} MB\n"
            f"Duration spread: {analysis['duration_differences']:.1f}s\n",
        )

    # ------------------------------------------------------------------
    # Deletion
    # ------------------------------------------------------------------
    def delete_selected_file(self) -> None:
        file_path = self._selected_path()
        if not file_path:
            return
        if not messagebox.askyesno(
            "Confirm Delete",
            f"Move to Recycle Bin?\n\n{file_path}",
        ):
            return

        report = self.deleter.delete(file_path)
        if not report.deleted:
            reason = report.failed[0][1] if report.failed else "unknown error"
            messagebox.showerror("Error", f"Failed to delete:\n{reason}")
            return

        self.database.remove_file(file_path)
        self._remove_path_from_results(file_path)
        self.logger.info("Deleted %s (%s)", file_path, report.method)

    def _remove_path_from_results(self, file_path: str) -> None:
        self.all_pairs = [
            pair
            for pair in self.all_pairs
            if file_path not in (pair[0], pair[1])
        ]
        self.refresh_results()

    def auto_delete_lower_quality(self) -> None:
        group_item = self._group_of_selection()
        if not group_item:
            messagebox.showwarning("No Selection", "Please select a duplicate group")
            return
        paths = self.group_items.get(group_item, [])
        if len(paths) < 2:
            messagebox.showwarning("Invalid Group", "Need at least 2 files")
            return

        metadata_map = self.database.get_metadata_map(paths)
        analysis = self.quality.analyze_duplicate_group(paths, metadata_map)
        to_delete = self._safe_delete_candidates(analysis)
        if not to_delete:
            messagebox.showinfo(
                "No Action",
                "No safe deletion candidates.\n"
                "Files with a much longer duration are never deleted automatically.",
            )
            return

        names = "\n".join(f"• {Path(path).name}" for path in to_delete)
        if not messagebox.askyesno(
            "Confirm Auto-Delete",
            f"Move {len(to_delete)} file(s) to Recycle Bin?\n\n{names}",
        ):
            return

        report = self.deleter.delete_many(to_delete)
        for path in report.deleted:
            self.database.remove_file(path)
        self.logger.info(
            "Auto-delete: %d moved (%s), %d failed, %.1f MB",
            report.count,
            report.method,
            len(report.failed),
            report.freed_bytes / (1024 * 1024),
        )
        self.all_pairs = self._prune_pairs(report.deleted)
        self.refresh_results()

    def delete_all_low_quality(self) -> None:
        selected = self.get_selected_groups()
        if not selected:
            messagebox.showwarning(
                "No Groups Selected",
                "Tick the Auto-Delete box next to the groups you want to process.",
            )
            return

        all_paths = [
            path for item in selected for path in self.group_items.get(item, [])
        ]
        if not messagebox.askyesno(
            "Confirm Batch Delete",
            f"Analyse {len(selected)} group(s) and move lower-quality copies to "
            f"the Recycle Bin?\n\nGroups with a duration mismatch are skipped.",
        ):
            return

        metadata_map = self.database.get_metadata_map(all_paths)
        candidates: List[str] = []
        skipped = 0
        for item in selected:
            paths = self.group_items.get(item, [])
            if len(paths) < 2:
                continue
            analysis = self.quality.analyze_duplicate_group(paths, metadata_map)
            group_candidates = self._safe_delete_candidates(analysis)
            if not group_candidates:
                skipped += 1
                continue
            candidates.extend(group_candidates)

        if not candidates:
            messagebox.showinfo("No Action", "No safe deletion candidates found.")
            return

        report = self.deleter.delete_many(candidates)
        for path in report.deleted:
            self.database.remove_file(path)

        self.logger.info(
            "Batch delete: %d moved (%s), %d failed, %d groups skipped",
            report.count,
            report.method,
            len(report.failed),
            skipped,
        )
        self.all_pairs = self._prune_pairs(report.deleted)
        self.refresh_results()
        messagebox.showinfo(
            "Batch Deletion Complete",
            f"Moved to Recycle Bin: {report.count}\n"
            f"Space freed: {report.freed_bytes / (1024 * 1024):.1f} MB\n"
            f"Failed: {len(report.failed)}\n"
            f"Groups skipped: {skipped}\n\n"
            f"Manifest: {self.deleter.manifest_path}",
        )

    @staticmethod
    def _safe_delete_candidates(analysis: Dict) -> List[str]:
        """Never delete a copy that is much longer than the one we keep."""
        recommendation = analysis.get("recommendation") or {}
        best = recommendation.get("best_file")
        if not best:
            return []
        best_duration = best["metadata"].get("duration", 0) or 0
        candidates = []
        for path in recommendation.get("delete", []):
            metadata = next(
                (
                    item["metadata"]
                    for item in analysis["files"]
                    if item["path"] == path
                ),
                {},
            )
            duration = metadata.get("duration", 0) or 0
            if duration > best_duration * 1.2 and duration > best_duration + 30:
                continue
            candidates.append(path)
        return candidates

    def _prune_pairs(self, deleted: List[str]) -> List[Tuple[str, str, float]]:
        removed = set(deleted)
        return [
            pair
            for pair in self.all_pairs
            if pair[0] not in removed and pair[1] not in removed
        ]

    def open_selected_file(self) -> None:
        file_path = self._selected_path()
        if not file_path:
            return
        try:
            os.startfile(file_path)  # type: ignore[attr-defined]
        except AttributeError:
            import subprocess

            opener = "open" if sys.platform == "darwin" else "xdg-open"
            subprocess.Popen([opener, file_path])
        except OSError as exc:
            messagebox.showerror("Error", str(exc))

    def show_in_explorer(self) -> None:
        file_path = self._selected_path()
        if not file_path:
            return
        if sys.platform == "win32":
            import subprocess

            subprocess.Popen(["explorer", "/select,", os.path.normpath(file_path)])
        else:
            self.open_selected_file()

    # ------------------------------------------------------------------
    # Checkboxes
    # ------------------------------------------------------------------
    def on_tree_click(self, event) -> None:
        if self.results_tree.identify("region", event.x, event.y) != "cell":
            return
        item = self.results_tree.identify("item", event.x, event.y)
        if not item or self.results_tree.parent(item):
            return
        if self.results_tree.identify("column", event.x, event.y) == "#1":
            self._set_group_checkbox(item, not self.group_checkbox_states.get(item, True))

    def _set_group_checkbox(self, item: str, state: bool) -> None:
        self.group_checkbox_states[item] = state
        values = list(self.results_tree.item(item, "values"))
        values[0] = "☑" if state else "☐"
        self.results_tree.item(item, values=values)

    def select_all_groups(self) -> None:
        for item in self.results_tree.get_children():
            if self.group_duration_safe.get(item, False):
                self._set_group_checkbox(item, True)
        self.logger.info("Selected all duration-safe groups")

    def deselect_all_groups(self) -> None:
        for item in self.results_tree.get_children():
            self._set_group_checkbox(item, False)

    def get_selected_groups(self) -> List[str]:
        return [
            item
            for item in self.results_tree.get_children()
            if self.group_checkbox_states.get(item, False)
        ]

    # ------------------------------------------------------------------
    # Database actions
    # ------------------------------------------------------------------
    def clear_cache(self) -> None:
        if not messagebox.askyesno("Clear Cache", "Delete all cached hashes?"):
            return
        self.database.clear_all()
        self.logger.info("Cache cleared")

    def compare_database(self) -> None:
        threshold = float(self.threshold_var.get())
        workers = int(self.workers_var.get())
        self.status_label.config(text="Comparing database...")
        self._set_busy(True)
        self._reset_results()
        self.all_pairs = []
        self.database_thread = threading.Thread(
            target=self._compare_database_background,
            args=(threshold, workers),
            daemon=True,
        )
        self.database_thread.start()

    def _compare_database_background(self, threshold: float, workers: int) -> None:
        try:
            scanner = VideoScanner(
                similarity_threshold=threshold,
                num_workers=workers,
                logger=self.logger,
            )
            result = scanner.compare_existing_database()
            if not self.is_closing:
                self.post(lambda: self.scan_complete(result))
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("Database comparison failed")
            message = f"Comparison failed: {exc}"
            self.post(lambda: messagebox.showerror("Error", message))
            self.post(lambda: self._set_busy(False))

    def show_database_stats(self) -> None:
        self.status_label.config(text="Reading database...")
        self._set_busy(True)
        threading.Thread(target=self._stats_background, daemon=True).start()

    def _stats_background(self) -> None:
        try:
            stats = VideoScanner(logger=self.logger).get_database_stats()
            text = (
                f"Total files: {stats['total_files']}\n"
                f"With hashes: {stats['files_with_hashes']}\n"
                f"Existing: {stats['existing_files']}\n"
                f"Missing: {stats['missing_files']}\n"
                f"Total size: {stats['total_size_mb']:.1f} MB\n"
                f"Database: {stats['database_path']}"
            )
            self.post(lambda: messagebox.showinfo("Database Statistics", text))
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("Statistics failed")
            message = f"Statistics failed: {exc}"
            self.post(lambda: messagebox.showerror("Error", message))
        finally:
            self.post(lambda: self._set_busy(False))
            self.post(lambda: self.status_label.config(text="Ready"))

    def clean_database(self) -> None:
        if not messagebox.askyesno(
            "Clean Database",
            "Remove entries for missing files and orphaned thumbnails?",
        ):
            return
        self.status_label.config(text="Cleaning database...")
        self._set_busy(True)
        threading.Thread(target=self._clean_background, daemon=True).start()

    def _clean_background(self) -> None:
        try:
            missing, orphaned = self.database.cleanup_missing_files()
            self.logger.info(
                "Cleanup: %d missing rows, %d orphaned thumbnails", missing, orphaned
            )
            text = (
                f"Removed {missing} missing entries\n"
                f"Removed {orphaned} orphaned thumbnails"
            )
            self.post(lambda: messagebox.showinfo("Cleanup Complete", text))
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("Cleanup failed")
            message = f"Cleanup failed: {exc}"
            self.post(lambda: messagebox.showerror("Error", message))
        finally:
            self.post(lambda: self._set_busy(False))
            self.post(lambda: self.status_label.config(text="Ready"))

    def generate_thumbnails(self) -> None:
        if not self.groups:
            messagebox.showwarning("No Results", "Run a scan first")
            return
        paths = sorted({path for group in self.groups for path in group})
        self.status_label.config(text="Generating thumbnails...")
        self._set_busy(True)
        self.thumbnail_thread = threading.Thread(
            target=self._generate_thumbnails_background, args=(paths,), daemon=True
        )
        self.thumbnail_thread.start()

    def _generate_thumbnails_background(self, paths: List[str]) -> None:
        try:
            scanner = VideoScanner(logger=self.logger)
            created = scanner.generate_thumbnails(paths, self.update_progress)
            if not self.is_closing:
                self.post(
                    lambda: self.status_label.config(
                        text=f"Thumbnails ready: {created}/{len(paths)}"
                    )
                )
                self.post(lambda: self._set_busy(False))
        except Exception as exc:  # noqa: BLE001
            self.logger.exception("Thumbnail generation failed")
            message = f"Thumbnails failed: {exc}"
            self.post(lambda: messagebox.showerror("Error", message))
            self.post(lambda: self._set_busy(False))
