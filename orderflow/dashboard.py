"""Tkinter / Matplotlib workstation. The worker publishes read-only views."""

from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, ttk

from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib.figure import Figure

from market_data.models import decimal_value
from matching_engine.demo import display_amount
from matching_engine.widgets import (
    AMBER, ASK, BID, BLUE, MUTED, PANEL, SMALL, TEXT, Hints, Row, Table, apply_theme,
)

from orderflow.models import ZERO
from orderflow.navigation import Navigation
from orderflow.plots import HeatPlot, depth, footprint, footprint_window, overview, profile
from orderflow.presentation import ladder_rows, price_text, quantity_text
from orderflow.recording import RECORDINGS
from orderflow.runtime import Workstation


def column(label, width, tip, anchor="e"):
    return label, width, anchor, tip


class TimedCanvas(FigureCanvasTkAgg):
    performance = None
    timing = (None, None)

    def draw(self):
        perf = self.performance
        started = perf.clock() if perf else None
        super().draw()
        if perf:
            completed = perf.clock()
            perf.duration("canvas draw ms", started, completed)
            perf.count("canvas draws")
            perf.display(*self.timing, completed)


def plot_area(parent, *, width=6, height=4):
    figure = Figure(figsize=(width, height), facecolor=PANEL, layout="constrained")
    canvas = TimedCanvas(figure, master=parent)
    widget = canvas.get_tk_widget()
    widget.configure(width=int(width * 75), height=int(height * 75), highlightthickness=0)
    widget.pack(fill="both", expand=True)
    return figure


def panel(parent, title):
    frame = ttk.Frame(parent, style="Panel.TFrame", padding=7)
    ttk.Label(frame, text=title, style="Panel.TLabel", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 4))
    return frame


class Dashboard:
    def __init__(self, root, station: Workstation, minimum):
        self.root = root
        self.station = station
        self.live_settings = station.settings
        self.closing = False
        self.switching = False
        self.last_drawn = None
        self.last_tab = None
        self.min_size = tk.StringVar(root, str(minimum))
        self.product = tk.StringVar(root, station.settings.symbol)
        self.record_name = tk.StringVar(root, "capture")
        self.dataset = tk.StringVar(root)
        self.speed = tk.StringVar(root, str(station.player.speed if station.player else 1))
        self.status = tk.StringVar(root)
        self.feedback = tk.StringVar(root)
        self.foot_choice = tk.StringVar(root, "Latest")
        self.foot_status = tk.StringVar(root)
        self.foot_mode = tk.StringVar(root, "Recent candles")
        self.timeframe = tk.StringVar(root, station.settings.interval)
        self.follow_live = tk.BooleanVar(root, True)
        self.book_detail = tk.StringVar(root, "Select a price level for exact quantities.")
        self.book_levels = {}
        self.book_key = None
        self.tape_key = None
        self.diagnostic_status = tk.StringVar(root)
        root.title("Coinbase Order Flow Workstation")
        root.minsize(980, 665)
        root.geometry(f"{min(1420, root.winfo_screenwidth() - 40)}x{min(880, root.winfo_screenheight() - 90)}")
        apply_theme(root)
        self.hints = Hints(root)
        ttk.Style(root).configure("Ladder.Treeview", rowheight=18)
        outer = ttk.Frame(root, padding=(14, 10))
        outer.pack(fill="both", expand=True)
        self._header(outer)
        self.tabs = ttk.Notebook(outer, style="Book.TNotebook")
        self.tabs.enable_traversal()
        self.tabs.pack(fill="both", expand=True, pady=(6, 4))
        self._overview()
        self._liquidity()
        self._footprint()
        self._recording()
        self._diagnostics()
        self.tabs.bind("<<NotebookTabChanged>>", lambda _: self.render(force=True))
        ttk.Label(outer, textvariable=self.feedback, foreground=AMBER, font=SMALL).pack(anchor="w")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.station.start()
        root.after(50, self._poll)

    def _header(self, outer):
        frame = ttk.Frame(outer)
        frame.pack(fill="x")
        ttk.Label(frame, text="Order Flow", font=("Segoe UI", 22, "bold")).pack(side="left", padx=(0, 9))
        self.mode = ttk.Label(frame, text="LIVE", style="Badge.TLabel")
        self.mode.pack(side="left", padx=(0, 14))
        ttk.Label(frame, text="Product", font=SMALL).pack(side="left", padx=(0, 4))
        box = ttk.Combobox(frame, textvariable=self.product, values=("BTC-USD", "ETH-USD", "SOL-USD"), width=10)
        box.pack(side="left")
        ttk.Button(frame, text="Go live", command=self.go_live).pack(side="left", padx=(6, 0))
        ttk.Button(frame, text="Glossary", command=self.glossary).pack(side="right")
        self.reset_cvd = ttk.Button(frame, text="Reset CVD", command=lambda: self.send("reset_cvd"))
        self.reset_cvd.pack(side="right", padx=(0, 6))
        self.hints.bind(self.reset_cvd, "Start a new running delta session. Candle and tape history stay visible.")

        cards = ttk.Frame(outer)
        cards.pack(fill="x", pady=(6, 1))
        self.metrics = []
        for index, (name, style, help_text) in enumerate((
            ("Last execution", "Panel.TLabel", "Latest observed trade by exchange timestamp."),
            ("Best bid", "Bid.TLabel", "Highest displayed resting bid in the latest fresh sample."),
            ("Best ask", "Ask.TLabel", "Lowest displayed resting ask in the latest fresh sample."),
            ("Spread", "Panel.TLabel", "Best ask minus best bid in the quote asset."),
            ("Book update age", "Panel.TLabel", "Elapsed time since receipt of the last L2 update."),
            ("Session CVD", "Blue.TLabel", "Running aggressive buy minus aggressive sell quantity."),
        )):
            cards.columnconfigure(index, weight=1, uniform="summary")
            card = ttk.Frame(cards, style="Panel.TFrame", padding=(9, 4))
            card.grid(row=0, column=index, sticky="ew", padx=(0, 4))
            label = ttk.Label(card, text=name, style="Muted.TLabel", font=SMALL)
            label.pack(anchor="w")
            self.hints.bind(label, help_text)
            value = ttk.Label(card, text="—", style=style, font=("Consolas", 11, "bold"))
            value.pack(anchor="w")
            self.metrics.append(value)
        ttk.Label(outer, textvariable=self.status, foreground=MUTED, font=SMALL).pack(anchor="w", pady=(3, 0))

    def _tab(self, name):
        pane = ttk.Frame(self.tabs, padding=5)
        self.tabs.add(pane, text=name)
        return pane

    def _overview(self):
        main = self._tab("Overview")
        main.columnconfigure(0, weight=3)
        main.columnconfigure(1, weight=2)
        main.rowconfigure((0, 1), weight=1, uniform="overview")
        charts = ttk.Frame(main, style="Panel.TFrame")
        charts.grid(row=0, column=0, rowspan=2, sticky="nsew", padx=(0, 6))
        chart_tools = ttk.Frame(charts, style="Panel.TFrame", padding=(5, 3))
        chart_tools.pack(fill="x")
        ttk.Label(chart_tools, text="Timeframe", style="Muted.TLabel").pack(side="left")
        self.interval_box = ttk.Combobox(chart_tools, textvariable=self.timeframe, width=5,
                                        values=("1m", "5m", "15m"), state="readonly")
        self.interval_box.pack(side="left", padx=4)
        apply_interval = ttk.Button(chart_tools, text="Apply · new session", command=self.apply_interval)
        apply_interval.pack(side="left")
        self.hints.bind(apply_interval, "Select a candle interval for a new live session. An active recording keeps its interval.")
        ttk.Button(chart_tools, text="Reset view", command=self.reset_overview).pack(side="right")
        guide = ttk.Label(chart_tools, text="Scroll to zoom · drag to pan", style="Muted.TLabel", font=SMALL)
        guide.pack(side="right", padx=5)
        self.hints.bind(guide, "Move the pointer over a candle for OHLCV, source and coverage.")
        self.overview_figure = plot_area(charts, width=7, height=5)
        self.overview_axes = self.overview_figure.subplots(4, 1, sharex=True,
                                                          gridspec_kw={"height_ratios": [3, 1, 1, 1.3]})
        self.overview_navigation = Navigation(self.overview_axes)
        book = panel(main, "Sampled Level 2 order book")
        book.grid(row=0, column=1, sticky="nsew", pady=(0, 5))
        levels = ttk.Frame(book, style="Panel.TFrame")
        levels.pack(fill="both", expand=True)
        levels.columnconfigure(0, weight=1)
        levels.rowconfigure((0, 2), weight=1, uniform="book-side")
        columns = (
            column("Price", 66, "Resting price in quote currency."),
            column("Quantity", 68, "Resting quantity at the price. Select for full precision."),
            column("Cumulative", 72, "Resting quantity from the best price through this level."),
        )
        self.ladders = {}
        for side, row in (("Ask", 0), ("Bid", 2)):
            table = Table(levels, columns, self.hints, bar_title=f"{side} size",
                          bar_help="Quantity relative to the largest of the listed levels across both sides.")
            table.tree.configure(style="Ladder.Treeview")
            table.grid(row=row, column=0, sticky="nsew")
            table.tree.bind("<<TreeviewSelect>>", self.inspect_level)
            self.ladders[side] = table
        self.quotes = ttk.Label(levels, text="Waiting for a fresh book", style="Blue.TLabel", font=SMALL)
        self.quotes.grid(row=1, column=0, sticky="ew", pady=2)
        ttk.Label(book, textvariable=self.book_detail, style="Muted.TLabel", font=SMALL).pack(anchor="w")
        tape = panel(main, "Time and Sales · executed trades")
        tape.grid(row=1, column=1, sticky="nsew")
        tools = ttk.Frame(tape, style="Panel.TFrame")
        tools.pack(fill="x", pady=(0, 3))
        label = ttk.Label(tools, text="Min size", style="Muted.TLabel", font=SMALL)
        label.pack(side="left")
        self.hints.bind(label, "Filters the display only. Every accepted trade enters the analytics.")
        entry = ttk.Entry(tools, textvariable=self.min_size, width=9)
        entry.pack(side="left", padx=4)
        entry.bind("<Return>", lambda _: self.render(force=True))
        ttk.Button(tools, text="Apply", command=lambda: self.render(force=True)).pack(side="left")
        self.tape = Table(tape, (
            column("Time UTC", 76, "Execution timestamp from Coinbase.", "w"),
            column("Price", 63, "Execution price in quote currency."),
            column("Size", 58, "Quantity actually traded."),
            column("Aggressor Side", 88, "Incoming buy or sell. Consecutive trades can share a side when "
                   "the same order takes several levels or separate orders arrive from that side.", "center"),
            column("Trade ID", 74, "Coinbase product-scoped trade ID."),
        ), self.hints, selectmode="none")
        self.tape.pack(fill="both", expand=True)

    def _liquidity(self):
        main = self._tab("Liquidity")
        main.columnconfigure(0, weight=3)
        main.columnconfigure(1, weight=2)
        main.rowconfigure(1, weight=1)
        controls = ttk.Frame(main)
        controls.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        self.heat_fields = {}
        for name, label in (
            ("bucket", "Price bucket"), ("heat_seconds", "Sample sec"), ("heat_samples", "Sample count"),
            ("heat_depth", "Depth / side"), ("heat_range", "Price buckets"),
        ):
            hint = ttk.Label(controls, text=label, font=SMALL)
            hint.pack(side="left", padx=(0, 4))
            self.hints.bind(hint, {
                "bucket": "Quote-currency width of each displayed price row.",
                "heat_seconds": "Seconds between scheduled snapshots of resting orders.",
                "heat_samples": "Number of recent time slots the chart retains.",
                "heat_depth": "Maximum price levels captured per side, from the best quote.",
                "heat_range": "Maximum number of price rows shown around the observed market.",
            }[name])
            var = tk.StringVar(self.root, str(getattr(self.station.settings, name)))
            self.heat_fields[name] = var
            ttk.Entry(controls, textvariable=var, width=6).pack(side="left", padx=(0, 8))
        restart = ttk.Button(controls, text="Apply to new live session", command=self.apply_sampling)
        restart.pack(side="left", padx=(0, 6))
        self.hints.bind(restart, "Changing buckets or sampling starts fresh observations and stops any current recording.")
        self.heat_frame = ttk.Frame(main, style="Panel.TFrame")
        self.heat_frame.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        self.heat = HeatPlot(plot_area(self.heat_frame, width=7))
        self.heat.bind()
        self.heat.on_follow = self.follow_live.set
        d = ttk.Frame(main, style="Panel.TFrame")
        d.grid(row=1, column=1, sticky="nsew")
        self.depth_figure = plot_area(d, width=4)
        self.depth_axes = self.depth_figure.add_subplot()
        footer = ttk.Frame(main)
        footer.grid(row=2, column=0, sticky="ew")
        ttk.Button(footer, text="Reset view", command=self.heat.reset).pack(side="right")
        ttk.Checkbutton(footer, text="Follow live", variable=self.follow_live,
                        command=lambda: self.heat.set_follow(self.follow_live.get())).pack(side="right", padx=4)
        ttk.Label(footer, text="Scroll to zoom · drag to pan · hover to inspect", foreground=MUTED,
                  font=SMALL).pack(side="left")

    def _footprint(self):
        main = self._tab("Footprint & Profile")
        main.columnconfigure(0, weight=3)
        main.columnconfigure(1, weight=2)
        main.rowconfigure(1, weight=1)
        top = ttk.Frame(main)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 5))
        mode = ttk.Combobox(top, state="readonly", textvariable=self.foot_mode, width=15,
                            values=("Recent candles", "Single candle"))
        mode.pack(side="left", padx=(0, 5))
        mode.bind("<<ComboboxSelected>>", self.reset_footprint)
        self.hints.bind(mode, "Show four chronological candles or inspect one. Use the time selector to choose the ending candle.")
        ttk.Button(top, text="Reset view", command=self.reset_footprint).pack(side="right")
        self.foot_select = ttk.Combobox(top, textvariable=self.foot_choice, state="readonly", width=16)
        self.foot_select.pack(side="left", padx=(0, 8))
        self.foot_select.bind("<<ComboboxSelected>>", self.reset_footprint)
        self.hints.bind(self.foot_select, "UTC opening time. In recent mode, this candle is the last one shown.")
        ttk.Label(top, textvariable=self.foot_status, font=SMALL).pack(side="left")
        frames = [ttk.Frame(main, style="Panel.TFrame") for _ in range(2)]
        for index, frame in enumerate(frames):
            frame.grid(row=1, column=index, sticky="nsew", padx=(0, 5) if index == 0 else 0)
        self.foot_figure, self.profile_figure = [plot_area(frame) for frame in frames]
        self.foot_axes = self.foot_figure.add_subplot()
        self.profile_axes = self.profile_figure.add_subplot()
        self.foot_navigation = Navigation([self.foot_axes], price_axis=self.foot_axes)

    def _recording(self):
        main = self._tab("Recording & Replay")
        form = panel(main, "Local market data")
        form.pack(fill="x", pady=(0, 8))
        row = ttk.Frame(form, style="Panel.TFrame")
        row.pack(fill="x", pady=(0, 7))
        ttk.Label(row, text="Recording name", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(row, textvariable=self.record_name, width=23).pack(side="left")
        ttk.Button(row, text="Start recording", command=lambda: self.send("record", self.record_name.get())).pack(
            side="left", padx=6
        )
        ttk.Button(row, text="Stop recording", command=lambda: self.send("stop_recording")).pack(side="left")
        row = ttk.Frame(form, style="Panel.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="Dataset", style="Muted.TLabel").pack(side="left", padx=(0, 6))
        ttk.Entry(row, textvariable=self.dataset, width=35).pack(side="left")
        for name, command in (("Browse", self.browse), ("Open replay", self.open_replay), ("Pause / resume", self.pause)):
            ttk.Button(row, text=name, command=command).pack(side="left", padx=(5, 0))
        speed = ttk.Combobox(row, textvariable=self.speed, values=("0.25", "0.5", "1", "2", "5", "10", "30"),
                             width=5)
        speed.pack(side="left", padx=(8, 4))
        speed.bind("<<ComboboxSelected>>", lambda _: self.send("speed", self.speed.get()))
        ttk.Button(row, text="Set speed ×", command=lambda: self.send("speed", self.speed.get())).pack(side="left")
        self.record_status = ttk.Label(form, style="Muted.TLabel")
        self.record_status.pack(anchor="w", pady=(6, 0))
        events = panel(main, "Connection, data gaps and recovery")
        events.pack(fill="both", expand=True)
        self.events = Table(events, (
            column("UTC", 93, "Local event or recording time.", "w"),
            column("Event", 90, "Connection, coverage incident, recovery or reset.", "w"),
            column("Detail", 430, "Status and details retained for this session.", "w"),
        ), self.hints, selectmode="none")
        self.events.pack(fill="both", expand=True)

    def _diagnostics(self):
        main = self._tab("Diagnostics")
        ttk.Label(main, textvariable=self.diagnostic_status, justify="left", wraplength=920).pack(
            anchor="w", pady=(0, 5))
        self.diagnostics = Table(main, (
            column("Measurement", 245, "Local durations use a monotonic clock. Exchange estimates use UTC.", "w"),
            column("Samples", 62, "Number of retained observations, up to 4,096 per metric."),
            column("p50", 62, "Median by nearest rank."),
            column("p95", 62, "At least 95% of retained measurements were at or below this value."),
            column("p99", 62, "At least 99% of retained measurements were at or below this value."),
            column("Max", 62, "Highest retained value."),
        ), self.hints, selectmode="none")
        self.diagnostics.pack(fill="both", expand=True)

    def reset_overview(self):
        self.overview_navigation.reset()
        self.render(force=True)

    def reset_footprint(self, _event=None):
        self.foot_navigation.reset()
        self.render(force=True)

    def inspect_level(self, event):
        selection = event.widget.selection()
        if selection and selection[0] in self.book_levels:
            side, price, size, total = self.book_levels[selection[0]]
            base, quote = self.station.settings.symbol.split("-")
            self.book_detail.set(f"{side} {price:f} {quote} · {size:f} {base} · cumulative {total:f}")

    def apply_interval(self):
        view = self.station.read()
        if view.mode == "REPLAY":
            self.timeframe.set(view.settings.interval)
            self.feedback.set("Replay uses the recorded timeframe. Select Go live to start another session.")
        elif self.station.recording.startswith("Recording ·") or not self.station.commands.empty():
            self.timeframe.set(view.settings.interval)
            self.feedback.set("Stop the recording or let the pending control finish before changing timeframe.")
        elif self.timeframe.get() != view.settings.interval:
            self.go_live()

    def send(self, name, value=None):
        if not self.station.send(name, value):
            self.feedback.set("Controls are currently busy. Try again after the next refresh.")

    def browse(self):
        initial = RECORDINGS if RECORDINGS.is_dir() else Path("data")
        path = filedialog.askdirectory(parent=self.root, initialdir=str(initial), title="Choose a recorded dataset")
        if path:
            self.dataset.set(path)

    def open_replay(self):
        try:
            speed = float(self.speed.get())
            if not .1 <= speed <= 100 or not self.dataset.get().strip():
                raise ValueError("Select a dataset and a replay speed from 0.1× to 100×.")
            self.switch(Workstation(self.live_settings, replay=Path(self.dataset.get()), speed=speed))
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.feedback.set(f"Cannot open replay: {error}")

    def go_live(self):
        try:
            self.live_settings = replace(self.live_settings, symbol=self.product.get(), interval=self.timeframe.get())
            self.switch(Workstation(self.live_settings))
        except ValueError as error:
            self.feedback.set(str(error))

    def apply_sampling(self):
        try:
            fields = {key: decimal_value(var.get()) if key == "bucket" else int(var.get())
                      for key, var in self.heat_fields.items()}
            self.live_settings = replace(self.live_settings, symbol=self.product.get(), **fields)
            self.switch(Workstation(self.live_settings))
        except ValueError as error:
            self.feedback.set(str(error))

    def pause(self):
        view = self.station.read()
        if view.mode == "REPLAY":
            self.send("pause", not view.playback.startswith("Paused"))

    def switch(self, station):
        if self.switching:
            return
        self.switching = True
        self.feedback.set("Closing the current session…")
        self.station.stop.set()

        def finish():
            if self.closing:
                return
            if self.station.worker.is_alive():
                self.root.after(75, finish)
                return
            self.station = station
            self.product.set(station.settings.symbol)
            self.foot_choice.set("Latest")
            self.timeframe.set(station.settings.interval)
            self.overview_navigation.reset()
            self.foot_navigation.reset()
            self.heat.viewport = None
            self.heat.follow_live = True
            self.follow_live.set(True)
            self.book_key = self.tape_key = None
            for key, field in self.heat_fields.items():
                field.set(str(getattr(station.settings, key)))
            self.last_drawn = None
            self.switching = False
            self.feedback.set("")
            self.station.start()

        finish()

    def close(self):
        self.closing = True
        self.station.stop.set()

        def finish():
            if self.station.worker.is_alive():
                self.root.after(75, finish)
            else:
                self.root.destroy()
        finish()

    def glossary(self):
        window = tk.Toplevel(self.root)
        window.title("Order flow concepts")
        window.configure(background=PANEL)
        box = ttk.Frame(window, style="Panel.TFrame", padding=12)
        box.pack(fill="both", expand=True)
        for term, definition in (
            ("Resting and executed", "L2 shows displayed orders waiting. The tape shows trades that occurred."),
            ("Aggressor", "The incoming order. Coinbase match side describes the resting maker, so the workstation inverts it."),
            ("Delta and CVD", "Buy volume minus sell volume per candle. CVD accumulates it during the session."),
            ("Footprint and imbalance", "Compare executed buy and sell quantity at the same candle and price bucket."),
            ("Liquidity heatmap", "Colour shows sampled resting size. Missing and unobserved cells have their own colours."),
            ("Data coverage", "Amber candles have partial or unconfirmed coverage. An unrecovered gap invalidates session CVD."),
        ):
            ttk.Label(box, text=term, style="Blue.TLabel").pack(anchor="w")
            ttk.Label(box, text=definition, style="Panel.TLabel", wraplength=430, justify="left").pack(anchor="w", pady=(0, 7))

    def _poll(self):
        if not self.closing:
            self.render()
            self.root.after(700, self._poll)

    def render(self, force=False):
        if self.closing or self.switching:
            return
        view, (published, trade_receipt, book_receipt) = self.station.read_display()
        tab = self.tabs.index("current")
        if not force and view is self.last_drawn and tab == self.last_tab:
            return
        self.last_drawn, self.last_tab = view, tab
        perf = self.station.perf
        start = perf.clock()
        perf.count("UI refreshes")
        self.mode.configure(text=view.mode)
        self.reset_cvd.configure(state="normal" if view.mode == "LIVE" else "disabled")
        sample = view.books[-1] if view.books and view.connection == "Live" and view.books[-1].status == "live" else None
        bid = sample.bids[0][0] if sample and sample.bids else None
        ask = sample.asks[0][0] if sample and sample.asks else None
        age = max(0, (view.at - sample.update_at).total_seconds()) if sample and sample.update_at else None
        values = (
            display_amount(view.last_trade.trade.price if view.last_trade else None), display_amount(bid),
            display_amount(ask), display_amount(ask - bid if bid is not None and ask is not None else None),
            f"{age:.1f}s" if age is not None else "—", display_amount(view.cvd),
        )
        for label, value in zip(self.metrics, values, strict=True):
            label.configure(text=value)
        self.status.set(
            f"{view.settings.symbol}  ·  {view.connection}  ·  Coverage {view.coverage}  ·  "
            f"{view.coverage_detail}  ·  Gaps {view.gaps}  ·  {view.playback or view.recording}"
        )
        if tab == 0:
            self._render_overview(view, sample)
            receipt = max((ns for ns in (trade_receipt, book_receipt if sample else None) if ns is not None),
                          default=None)
            self._draw((published, receipt), self.overview_figure)
        elif tab == 1:
            self.heat.draw(view)
            depth(self.depth_axes, view)
            self._draw((published, book_receipt), self.heat.figure, self.depth_figure)
        elif tab == 2:
            self._render_footprint(view)
            self._draw((published, trade_receipt if self.foot_choice.get() == "Latest" else None),
                       self.foot_figure, self.profile_figure)
        elif tab == 3:
            self.record_status.configure(text=f"{view.recording}  ·  {view.playback}  ·  Coverage {view.coverage}")
            self.events.replace((
                Row(str(i), (at.strftime("%H:%M:%S"), kind.replace("_", " "), message), AMBER if kind == "gap" else TEXT)
                for i, (at, kind, message) in enumerate(reversed(view.notices))
            ), empty="No connection or recovery events")
        else:
            self._render_diagnostics()
        perf.duration("UI update and chart build ms", start)
        if tab >= 3:
            self.root.after_idle(lambda: perf.display(published, None, perf.clock()))

    def _draw(self, timing, *figures):
        for figure in figures:
            figure.canvas.performance = self.station.perf
            figure.canvas.timing = timing
            figure.canvas.draw_idle()

    def _render_diagnostics(self):
        stats = self.station.perf.summary()
        rates = stats["rates"]
        self.diagnostic_status.set(
            f"10 s rates · WS {rates.get('websocket messages', 0):.1f} msg/s · "
            f"matches {rates.get('websocket matches', 0):.1f}/s · "
            f"UI {rates.get('UI refreshes', 0):.1f}/s · canvas {rates.get('canvas draws', 0):.1f}/s\n"
            "Exchange timestamp differences include clock offset and publication delay. "
            "Ping RTT is measured separately. CPU uses one core as 100%."
        )
        self.diagnostics.replace((
            Row(name, (name, d.count, *(f"{value:.3f}" for value in (d.p50, d.p95, d.p99, d.maximum))))
            for name, d in sorted(stats["metrics"].items())
        ), empty="Waiting for measurements")

    def _render_overview(self, view, sample):
        overview(self.overview_axes, view)
        self.overview_navigation.update(view)
        self.interval_box.configure(state="readonly" if view.mode == "LIVE" else "disabled")
        self._render_ladder(sample, view.settings.symbol)
        try:
            minimum = decimal_value(self.min_size.get())
            if not minimum.is_finite() or minimum < 0:
                raise ValueError("Tape minimum must be finite and nonnegative")
            if self.feedback.get().startswith("Tape minimum"):
                self.feedback.set("")
        except ValueError:
            self.feedback.set("Tape minimum must be a finite, nonnegative number.")
            minimum = ZERO
        tape_key = view.tape, minimum
        if self.tape_key != tape_key:
            self.tape_key = tape_key
            self.tape.replace((
                Row(str(item.trade.trade_id), (
                    item.trade.timestamp.strftime("%H:%M:%S.%f")[:-3],
                    price_text(item.trade.price), quantity_text(item.trade.quantity),
                    item.trade.aggressor_side.title(), item.trade.trade_id,
                ), BID if item.trade.aggressor_side == "buy" else ASK)
                for item in view.time_and_sales(minimum)
            ), empty="No trades at the current tape minimum")

    def _render_ladder(self, sample, symbol):
        key = (sample.asks, sample.bids) if sample else ()
        if key == self.book_key:
            return
        self.book_key = key
        self.book_levels.clear()
        self.book_detail.set("Select a price level for exact quantities.")
        asks, bids = ladder_rows(sample, 10)
        scale = max((size for _, size, _ in (*asks, *bids)), default=ZERO)
        ask = asks[-1][0] if asks else None
        bid = bids[0][0] if bids else None
        spread = ask - bid if ask is not None and bid is not None else None
        quote = symbol.split("-")[1]
        self.quotes.configure(text=(f"Best ask {price_text(ask)}  ·  Spread {price_text(spread)} {quote}  ·  "
                                    f"Best bid {price_text(bid)}" if sample else "Waiting for a fresh book"))
        for side, prices, colour, best in (("Ask", asks, ASK, ask), ("Bid", bids, BID, bid)):
            table = self.ladders[side]
            current = table.tree.selection()
            rows = []
            for price, size, total in prices:
                key = f"{side} {price}"
                self.book_levels[key] = side, price, size, total
                size_px = max(1, int(Table.BAR_WIDTH * size / scale)) if scale and size else 0
                highlight = None
                if price == best:
                    highlight = "#352532" if side == "Ask" else "#193733"
                rows.append(Row(key, (price_text(price), quantity_text(size), quantity_text(total)),
                                colour, highlight, ((colour, size_px),)))
            selected = current[0] if current else None
            table.replace(rows, empty=f"No {side.lower()} levels", selected=selected)
            if selected not in self.book_levels and side == "Ask" and asks:
                table.tree.yview_moveto(1)

    def _render_footprint(self, view):
        rows = {item.candle.open_time.strftime("%m-%d %H:%M"): item
                for item in view.candles if item.volume is not None}
        rows = dict(list(rows.items())[-12:])
        self.foot_select.configure(values=("Latest", *reversed(rows)))
        ordered = tuple(rows.values())
        selected = rows.get(self.foot_choice.get(), ordered[-1] if ordered else None)
        self.foot_status.set(
            f"Buy {display_amount(selected.volume.buy)}  Sell {display_amount(selected.volume.sell)}  "
            f"Delta {display_amount(selected.volume.delta)}  ·  {selected.coverage}  ·  Profile {view.profile.coverage}"
            if selected else f"Waiting for classified trades  ·  Profile {view.profile.coverage}"
        )
        if self.foot_mode.get() == "Single candle":
            footprint(self.foot_axes, selected, view)
        else:
            end = ordered.index(selected) + 1 if selected is not None else 0
            footprint_window(self.foot_axes, ordered[max(0, end - 4):end], view)
        self.foot_navigation.update()
        profile(self.profile_axes, view)


def show_dashboard(station, minimum):
    root = tk.Tk()
    Dashboard(root, station, minimum)
    root.mainloop()
