"""Interactive, offline Tk workspace for the matching engine."""

from collections import deque
from decimal import localcontext
import tkinter as tk
from tkinter import ttk

from market_data.models import decimal_value

from matching_engine.book_views import read_book_views
from matching_engine.demo import display_amount, run_demo, seeded_engine
from matching_engine.depth_chart import DepthChart
from matching_engine.engine import MatchingEngine, OrderRejected
from matching_engine.models import ARITHMETIC, ZERO
from matching_engine.presentation import (
    FILTERS, GLOSSARY, STATUS_LABELS, affected_level, average_fill_price, executions_for,
    fill_reason, filter_orders, order_name, segment_widths, submission_reason,
)
from matching_engine.widgets import (
    AMBER, ASK, BID, BLUE, BODY, BORDER, INPUT, MONO, MUTED, PANEL, SMALL, TEXT,
    Hints, Row, Table, apply_theme,
)

STATUS_COLORS = {"resting": BLUE, "partially_filled": AMBER, "filled": BID, "cancelled": ASK}
BID_LEVEL, ASK_LEVEL, RECENT = "#204137", "#482f3a", "#274763"
LADDER_COLUMNS = (
    ("Order", 94, "w", "Sample orders came with the sample book. Your orders were submitted from this window."),
    ("Queue", 44, "center", GLOSSARY["Queue position"]),
    ("Price", 55, "e", "Resting limit price in the quote currency."),
    ("Open qty", 58, "e", "Quantity still available to trade."),
)
LEVEL_COLUMNS = (
    ("Price", 56, "e", "Limit price in the quote currency."),
    ("Resting qty", 70, "e", "Sum of the open quantities at this price."),
    ("Orders", 44, "center", "Number of individual orders still resting at this price."),
    ("Cumulative qty", 97, "e", "Resting quantity at this price and all better prices on the same side."),
)
ORDER_COLUMNS = (
    ("Order", 98, "w", "Select an order to inspect its fills and current quantities."),
    ("Side", 36, "center", "A buy seeks base units. A sell offers base units."),
    ("Filled", 47, "e", "Quantity already traded."),
    ("Open", 45, "e", "Quantity still waiting on the book."),
    ("Status", 88, "w", "Resting and partially filled orders can still trade. Filled and cancelled orders are closed."),
)
TRADE_COLUMNS = (
    ("Trade", 42, "w", "Sequential number assigned to the simulated execution."),
    ("Price", 55, "e", "Execution price of the resting order."),
    ("Qty", 42, "e", "Quantity that changed hands in this execution."),
    ("Taker side", 67, "center", "The incoming order's side. Buy is green, sell is red."),
    ("Maker", 87, "w", GLOSSARY["Maker"]),
    ("Taker", 87, "w", GLOSSARY["Taker"]),
)


class MatchingDashboard:
    def __init__(self, root: tk.Tk, symbol: str) -> None:
        self.root = root
        self.symbol = symbol
        self.engine = seeded_engine(symbol)
        self.side = tk.StringVar(root, value="buy")
        self.order_type = tk.StringVar(root, value="market")
        self.quantity = tk.StringVar(root, value="4")
        self.limit_price = tk.StringVar(root, value="99")
        self.order_filter = tk.StringVar(root, value=FILTERS[0])
        self.ticket_hint = tk.StringVar(root)
        self.activity_hint = tk.StringVar(root, value="Sample book ready")
        self.inspected_id = None
        self.latest_id = None
        self.reports = {}
        self.new_trades = set()
        self.affected = set()
        self.demo_orders = deque()
        self.demo_fills = deque()
        self.previous_demo_fill = None

        root.title("Simulated Exchange Matching Engine")
        root.minsize(1000, 690)
        root.geometry(f"{min(1320, root.winfo_screenwidth() - 50)}x"
                      f"{min(850, root.winfo_screenheight() - 100)}")
        apply_theme(root)
        self.hints = Hints(root)
        panel = ttk.Frame(root, padding=(16, 12, 16, 10))
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=5)
        panel.rowconfigure(4, weight=4)

        self._header(panel)
        self.market_cards = self._cards(panel, 1, (
            ("Best bid", "Bid.TLabel", "The highest price a resting buyer is offering."),
            ("Best ask", "Ask.TLabel", "The lowest price a resting seller will accept."),
            ("Spread", "Panel.TLabel", "Best ask minus best bid."),
            ("Mid-price", "Panel.TLabel", "Halfway between the best bid and best ask."),
            ("Remaining liquidity", "Panel.TLabel", "All resting base units on each side of the simulated book."),
        ))
        self._workspace(panel)
        self._execution_cards(panel)
        self._history(panel)
        self._activity(panel)
        self._sync_ticket()
        self._refresh()
        self._write_activity(
            "Sample book loaded. Two orders share the best ask, and an older order waits at a higher price.",
            "Try a market buy of 4 to see which orders fill first.",
        )

    def _header(self, parent):
        header = ttk.Frame(parent)
        header.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        header.columnconfigure(2, weight=1)
        ttk.Label(header, text=self.symbol, font=("Segoe UI", 25, "bold")).grid(row=0, column=0, sticky="w")
        ttk.Label(header, text="SIMULATION", style="Badge.TLabel", font=("Segoe UI", 10, "bold")).grid(
            row=0, column=1, padx=(12, 0)
        )
        actions = ttk.Frame(header)
        actions.grid(row=0, column=3, sticky="e")
        for label, action in (
            ("Load sample", self._load_sample), ("Run demo", self._run_demo),
            ("Step demo", self._start_steps), ("Next step", self._next_step),
            ("Reset", self._reset), ("Glossary", self._glossary),
        ):
            button = ttk.Button(actions, text=label, command=action)
            button.pack(side="left", padx=(5, 0))
            if label == "Next step":
                self.next_button = button

    def _cards(self, parent, row, labels):
        strip = ttk.Frame(parent)
        strip.grid(row=row, column=0, sticky="ew", pady=(0, 8))
        values = []
        for column, (label, style, tip) in enumerate(labels):
            strip.columnconfigure(column, weight=1, uniform="cards")
            card = ttk.Frame(strip, style="Panel.TFrame", padding=(10, 5))
            card.grid(row=0, column=column, sticky="nsew", padx=(0, 5) if column < len(labels) - 1 else 0)
            title = ttk.Label(card, text=label, style="Muted.TLabel", font=SMALL)
            title.pack(anchor="w")
            self.hints.bind(title, tip)
            value = ttk.Label(card, text="—", style=style, font=MONO)
            value.pack(anchor="w")
            self.hints.bind(value, tip)
            values.append(value)
        return values

    def _workspace(self, parent):
        workspace = ttk.Frame(parent)
        workspace.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
        workspace.columnconfigure(0, minsize=222)
        workspace.columnconfigure(1, weight=1)
        workspace.rowconfigure(0, weight=1)
        self._ticket(workspace)

        tabs = ttk.Notebook(workspace, style="Book.TNotebook")
        tabs.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        tabs.enable_traversal()
        self.ladders = self._book_tab(tabs, "Individual Orders (L3-style)", individual=True)
        self.price_levels = self._book_tab(tabs, "Aggregated Price Levels (L2)", individual=False)
        self._depth_tab(tabs)

    def _book_tab(self, tabs, label, *, individual):
        pane = ttk.Frame(tabs)
        pane.columnconfigure((0, 1), weight=1, uniform="ladders")
        pane.rowconfigure(0, weight=1)
        tabs.add(pane, text=label, padding=(0, 4, 0, 0))
        titles = ("Active Buy Orders", "Active Sell Orders") if individual else ("Bid Price Levels", "Ask Price Levels")
        tables = {}
        for column, (side, title, style) in enumerate(zip(("buy", "sell"), titles, ("Bid.TLabel", "Ask.TLabel"))):
            body, _ = self._section(pane, title, 0, column, title_style=style)
            if individual:
                table = Table(body, LADDER_COLUMNS, self.hints, bar_title="Size")
                table.tree.bind("<<TreeviewSelect>>", self._choose_order)
            else:
                table = Table(
                    body, LEVEL_COLUMNS, self.hints, bar_title="Size", selectmode="none",
                    bar_help="Total resting quantity at this price, scaled to the largest level across both sides.",
                )
            table.pack(fill="both", expand=True)
            tables[side] = table
        return tables

    def _depth_tab(self, tabs):
        from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

        pane = ttk.Frame(tabs, style="Panel.TFrame", padding=(8, 4, 8, 4))
        tabs.add(pane, text="Market Depth", padding=(0, 4, 0, 0))
        header = ttk.Frame(pane, style="Panel.TFrame")
        header.pack(fill="x")
        for text, style in (
            ("Simulated depth", "Panel.TLabel"),
            ("Bid · green dashes at best", "Bid.TLabel"),
            ("Ask · red dashes at best", "Ask.TLabel"),
            ("Midpoint · dotted", "Muted.TLabel"),
        ):
            ttk.Label(header, text=text, style=style, font=SMALL).pack(side="left", padx=(0, 10))
        self.depth_chart = DepthChart(self.symbol)
        reset = ttk.Button(header, text="Reset zoom", command=self.depth_chart.reset_zoom)
        reset.pack(side="right")
        self.hints.bind(reset, "Hover over prices for cumulative size. Scroll to zoom the price axis.")

        canvas = FigureCanvasTkAgg(self.depth_chart.figure, master=pane)
        widget = canvas.get_tk_widget()
        widget.configure(width=500, height=125, highlightthickness=0)
        widget.pack(fill="both", expand=True)
        self.depth_chart.connect_events()

    @staticmethod
    def _section(parent, title, row, column, *, title_style="Panel.TLabel"):
        panel = ttk.Frame(parent, style="Panel.TFrame", padding=(9, 5, 9, 6))
        panel.grid(row=row, column=column, sticky="nsew", padx=(0, 6) if column == 0 else (3, 0))
        panel.rowconfigure(1, weight=1)
        panel.columnconfigure(0, weight=1)
        heading = ttk.Frame(panel, style="Panel.TFrame")
        heading.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        ttk.Label(heading, text=title, style=title_style, font=("Segoe UI", 11, "bold")).pack(side="left")
        body = ttk.Frame(panel, style="Panel.TFrame")
        body.grid(row=1, column=0, sticky="nsew")
        return body, heading

    def _ticket(self, parent):
        body, _ = self._section(parent, "Order ticket", 0, 0)
        body.columnconfigure((0, 1), weight=1, uniform="ticket")
        self.side_buttons = {}
        self.type_buttons = {}
        for row, buttons, values, variable in (
            (0, self.side_buttons, ("buy", "sell"), self.side),
            (1, self.type_buttons, ("market", "limit"), self.order_type),
        ):
            for column, value in enumerate(values):
                button = ttk.Button(body, text=value.title(),
                                    command=lambda v=value, var=variable: self._set_ticket(var, v))
                button.grid(row=row, column=column, sticky="ew", padx=(0, 3) if column == 0 else (3, 0),
                            pady=(0, 4))
                if row == 1:
                    self.hints.bind(button, GLOSSARY[f"{value.title()} order"])
                buttons[value] = button
        for column, (label, variable) in enumerate((("Quantity", self.quantity), ("Limit price", self.limit_price))):
            ttk.Label(body, text=label, style="Muted.TLabel", font=SMALL).grid(row=2, column=column, sticky="w")
            field = ttk.Entry(body, textvariable=variable, width=8)
            field.grid(row=3, column=column, sticky="ew", padx=(0, 3) if column == 0 else (3, 0), pady=(0, 5))
            field.bind("<Return>", lambda _: self._submit())
            if column == 1:
                self.limit_entry = field
        self.submit_button = ttk.Button(body, command=self._submit)
        self.submit_button.grid(row=4, column=0, sticky="ew", padx=(0, 3))
        self.cancel_button = ttk.Button(body, text="Cancel selected", command=self._cancel)
        self.cancel_button.grid(row=4, column=1, sticky="ew", padx=(3, 0))
        self.hints.bind(self.cancel_button, "Select a resting order in Individual Orders or Order History to cancel it.")
        ttk.Label(body, textvariable=self.ticket_hint, style="Muted.TLabel", font=SMALL,
                  wraplength=200, justify="left").grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _execution_cards(self, parent):
        area = ttk.Frame(parent)
        area.grid(row=3, column=0, sticky="ew", pady=(0, 2))
        area.columnconfigure(0, weight=1)
        self.inspection_title = ttk.Label(area, text="Execution summary", font=("Segoe UI", 11, "bold"))
        self.inspection_title.grid(row=0, column=0, sticky="w", pady=(0, 3))
        self.execution_cards = self._cards(area, 1, (
            ("Filled quantity", "Bid.TLabel", "Units traded so far as either maker or taker."),
            ("Remaining on book", "Blue.TLabel", "Open units that may still trade."),
            ("Cancelled quantity", "Ask.TLabel", "Units removed without trading."),
            ("Average fill price", "Panel.TLabel", GLOSSARY["Average fill price"]),
            ("Arrival slippage", "Panel.TLabel", GLOSSARY["Arrival slippage"]),
        ))

    def _history(self, parent):
        history = ttk.Frame(parent)
        history.grid(row=4, column=0, sticky="nsew", pady=(0, 8))
        history.columnconfigure((0, 1), weight=1, uniform="history")
        history.rowconfigure(0, weight=1)
        orders, header = self._section(history, "Order History", 0, 0)
        control = ttk.Combobox(header, textvariable=self.order_filter, values=FILTERS, state="readonly", width=13)
        control.pack(side="right")
        control.bind("<<ComboboxSelected>>", self._change_filter)
        self.hints.bind(control, "Active shows any open quantity. Partially filled shows orders still open after a fill.")
        self.orders = Table(orders, ORDER_COLUMNS, self.hints, bar_title="Progress")
        self.orders.pack(fill="both", expand=True)
        self.orders.tree.bind("<<TreeviewSelect>>", self._choose_order)
        trades, header = self._section(history, "Executed Trades", 0, 1)
        self.all_trades = ttk.Button(header, text="Show all", command=self._clear_inspection)
        self.all_trades.pack(side="right")
        self.trade_scope = ttk.Label(header, style="Muted.TLabel", font=SMALL)
        self.trade_scope.pack(side="right", padx=(0, 8))
        self.trades = Table(trades, TRADE_COLUMNS, self.hints)
        self.trades.pack(fill="both", expand=True)

    def _activity(self, parent):
        block = ttk.Frame(parent, style="Panel.TFrame", padding=(9, 5, 9, 6))
        block.grid(row=5, column=0, sticky="ew")
        block.columnconfigure(0, weight=1)
        ttk.Label(block, text="Activity log", style="Panel.TLabel", font=("Segoe UI", 11, "bold")).grid(
            row=0, column=0, sticky="w", pady=(0, 3)
        )
        ttk.Label(block, textvariable=self.activity_hint, style="Muted.TLabel", font=SMALL).grid(
            row=0, column=0, sticky="e"
        )
        self.log = tk.Text(block, height=3, wrap="word", relief="flat", bg=INPUT, fg=TEXT, font=SMALL,
                           padx=7, pady=4, state="disabled", highlightthickness=0)
        self.log.tag_configure("headline", foreground=BLUE, font=("Segoe UI", 9, "bold"))
        self.log.grid(row=1, column=0, sticky="ew")
        scroll = ttk.Scrollbar(block, orient="vertical", command=self.log.yview)
        scroll.grid(row=1, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scroll.set)

    def _write_activity(self, headline, *details):
        self.log.configure(state="normal")
        self.log.insert("1.0", "\n".join((*details, "")) + "\n")
        self.log.insert("1.0", headline + "\n", "headline")
        self.log.yview_moveto(0)
        self.log.configure(state="disabled")

    def _set_ticket(self, variable, value):
        variable.set(value)
        self._sync_ticket()

    def _sync_ticket(self):
        side, kind = self.side.get(), self.order_type.get()
        color = "Buy.TButton" if side == "buy" else "Sell.TButton"
        for key, button in self.side_buttons.items():
            button.configure(style=color if side == key else "TButton")
        for key, button in self.type_buttons.items():
            button.configure(style="Selected.TButton" if kind == key else "TButton")
        self.limit_entry.configure(state="normal" if kind == "limit" else "disabled")
        self.submit_button.configure(text=f"Submit {side}", style=color)
        self.ticket_hint.set(
            "Takes available prices. Unfilled quantity cancels." if kind == "market"
            else "Pays at most your limit. Unfilled quantity rests." if side == "buy"
            else "Accepts at least your limit. Unfilled quantity rests."
        )
        self._sync_actions()

    def _sync_actions(self):
        guiding = bool(self.demo_orders or self.demo_fills)
        self.next_button.configure(state="normal" if guiding else "disabled")
        self.submit_button.configure(state="disabled" if guiding else "normal")
        selected = self.engine.get_order(self.inspected_id) if self.inspected_id else None
        self.cancel_button.configure(state="normal" if not guiding and selected and selected.remaining_quantity
                                     else "disabled")

    def _choose_order(self, event):
        selected = event.widget.selection()
        if selected and selected[0] != self.inspected_id:
            self.inspected_id = selected[0]
            for table in (self.orders, *self.ladders.values()):
                if table.tree is not event.widget:
                    table.tree.selection_remove(*table.tree.selection())
            self._inspect()

    def _clear_inspection(self):
        self.inspected_id = None
        for table in (self.orders, *self.ladders.values()):
            table.tree.selection_remove(*table.tree.selection())
        self._inspect()

    def _change_filter(self, event=None):
        self._render_orders()

    def _submit(self):
        if self.demo_orders or self.demo_fills:
            return
        try:
            kind = self.order_type.get()
            quantity = decimal_value(self.quantity.get())
            price = decimal_value(self.limit_price.get()) if kind == "limit" else None
            report = self.engine.submit(
                f"ORDER-{len(self.engine.orders) + 1}", self.side.get(), kind, quantity, price
            )
        except ValueError as error:
            self._write_activity("Order rejected", str(error))
            return
        self.inspected_id = None
        self._mark_submission(report)
        self._describe_report(report)
        self._refresh()

    def _cancel(self):
        if self.inspected_id is None or self.demo_orders or self.demo_fills:
            return
        try:
            order = self.engine.cancel(self.inspected_id)
        except OrderRejected as error:
            self._write_activity("Cancellation rejected", str(error))
            return
        self.new_trades.clear()
        self.affected = {(order.side, order.limit_price)}
        self.activity_hint.set("Resting order cancelled")
        self._write_activity(
            f"{order_name(order.order_id)} · Cancelled {display_amount(order.cancelled_quantity)} open units.",
            "The order left its queue. Any earlier fills are still in Executed Trades.",
        )
        self._refresh()

    def _start_session(self, engine):
        self.engine = engine
        self.inspected_id = self.latest_id = None
        self.reports.clear()
        self.new_trades.clear()
        self.affected.clear()
        self.demo_orders.clear()
        self.demo_fills.clear()
        self.previous_demo_fill = None
        self.order_filter.set(FILTERS[0])
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _reset(self):
        self._start_session(MatchingEngine(self.symbol))
        self.activity_hint.set("Empty book")
        self._write_activity("Simulation reset", "Submit a limit order to add the first resting order.")
        self._refresh()

    def _load_sample(self):
        self._start_session(seeded_engine(self.symbol))
        self.activity_hint.set("Sample book ready")
        self._write_activity("Sample book loaded", "Try a market buy of 4 to see price priority and FIFO in action.")
        self._refresh()

    def _mark_submission(self, report):
        self.reports[report.order.order_id] = report
        self.latest_id = report.order.order_id
        self.new_trades = {fill.trade_id for fill in report.executions}
        self.affected = {affected_level(fill) for fill in report.executions}
        self.activity_hint.set("New fills and affected levels highlighted" if self.new_trades else "Order processed")

    def _describe_report(self, report):
        explanations = []
        previous = None
        for fill in report.executions:
            explanations.append(fill_reason(fill, previous))
            previous = fill
        self._write_activity(f"{order_name(report.order.order_id)} · {submission_reason(report)}", *explanations)

    def _run_demo(self):
        engine, reports = run_demo(self.symbol)
        self._start_session(engine)
        for report in reports:
            self._mark_submission(report)
            self._describe_report(report)
        self.new_trades = {fill.trade_id for fill in engine.trades}
        self.affected = {affected_level(fill) for fill in engine.trades}
        self.activity_hint.set("Demo complete · Select an order to inspect")
        self._refresh()

    def _start_steps(self):
        self._start_session(seeded_engine(self.symbol))
        _, reports = run_demo(self.symbol)
        self.demo_orders.extend(report.order for report in reports)
        self.activity_hint.set("Guided demo ready")
        self._write_activity(
            "Step demo · Click Next step to submit a market buy of 4.",
            "Each submission matches immediately. Subsequent steps highlight its recorded fills in order.",
        )
        self._refresh()

    def _next_step(self):
        if not (self.demo_orders or self.demo_fills):
            return
        self.inspected_id = None
        if not self.demo_fills:
            order = self.demo_orders.popleft()
            report = self.engine.submit(order.order_id, order.side, order.order_type,
                                        order.original_quantity, order.limit_price)
            self._mark_submission(report)
            self.demo_fills.extend(report.executions)
            self.previous_demo_fill = None
            if not self.demo_fills:
                self._describe_report(report)
                self._refresh()
                return

        fill = self.demo_fills.popleft()
        self.new_trades = {fill.trade_id}
        self.affected = {affected_level(fill)}
        explanation = fill_reason(fill, self.previous_demo_fill)
        self.previous_demo_fill = fill
        if self.demo_fills:
            hint = "Next step highlights the next fill. The book shows the whole submission."
        else:
            self._describe_report(self.reports[self.latest_id])
            hint = "Next step submits the crossing limit sell." if self.demo_orders else "Guided demo complete."
        self.activity_hint.set("Guided matching walkthrough")
        self._write_activity(explanation, hint)
        self._refresh()
        self.trades.tree.see(str(fill.trade_id))

    def _refresh(self):
        book = read_book_views(self.engine)
        metrics = book.metrics
        with localcontext(ARITHMETIC):
            quotes = (metrics.best_bid, metrics.best_ask, metrics.spread, metrics.mid_price)
        values = [display_amount(value) for value in quotes]
        values.append(
            f"Buy {display_amount(metrics.bid_liquidity)}  /  Sell {display_amount(metrics.ask_liquidity)}"
        )
        for label, value in zip(self.market_cards, values, strict=True):
            label.configure(text=value)

        largest_order = max(
            (entry.order.remaining_quantity for entry in (*book.buy_orders, *book.sell_orders)), default=ZERO
        )
        self._render_ladder("buy", book.buy_orders, largest_order)
        self._render_ladder("sell", book.sell_orders, largest_order)
        largest_level = max((level.quantity for level in (*book.bids, *book.asks)), default=ZERO)
        self._render_price_levels("buy", book.bids, largest_level)
        self._render_price_levels("sell", book.asks, largest_level)
        self.depth_chart.update(metrics)
        self._render_orders()
        self._inspect()

    def _render_ladder(self, side, entries, largest):
        tone = BID if side == "buy" else ASK
        best_color = BID_LEVEL if side == "buy" else ASK_LEVEL
        best = entries[0].order.limit_price if entries else None
        rows = []
        for entry in entries:
            order = entry.order
            price = order.limit_price
            width, = segment_widths((order.remaining_quantity,), largest, Table.BAR_WIDTH)
            highlight = RECENT if (side, price) in self.affected else best_color if price == best else None
            queue = "#1 ›" if entry.position == 1 else f"#{entry.position}"
            rows.append(Row(order.order_id, (
                order_name(order.order_id), queue, display_amount(price), display_amount(order.remaining_quantity),
            ), tone, highlight, ((tone, width),)))
        self.ladders[side].replace(rows, selected=self.inspected_id, empty=f"No active {side} orders")

    def _render_price_levels(self, side, entries, largest):
        tone = BID if side == "buy" else ASK
        best_color = BID_LEVEL if side == "buy" else ASK_LEVEL
        rows = []
        for index, level in enumerate(entries):
            width, = segment_widths((level.quantity,), largest, Table.BAR_WIDTH)
            highlight = RECENT if (side, level.price) in self.affected else best_color if index == 0 else None
            rows.append(Row(str(level.price), (
                display_amount(level.price), display_amount(level.quantity), level.order_count,
                display_amount(level.cumulative),
            ), tone, highlight, ((tone, width),)))
        self.price_levels[side].replace(rows, empty=f"No resting {side} price levels")

    def _render_orders(self):
        filtered = filter_orders(self.engine.orders, self.order_filter.get())
        rows = []
        for order in reversed(filtered):
            quantities = (order.filled_quantity, order.remaining_quantity, order.cancelled_quantity)
            widths = segment_widths(quantities, order.original_quantity, Table.BAR_WIDTH)
            rows.append(Row(order.order_id, (
                order_name(order.order_id), order.side.title(), display_amount(order.filled_quantity),
                display_amount(order.remaining_quantity), STATUS_LABELS[order.status],
            ), STATUS_COLORS[order.status], bar=tuple(zip((BID, BLUE, ASK), widths, strict=True))))
        self.orders.replace(rows, selected=self.inspected_id,
                            empty="No orders match this filter" if self.engine.orders else "No orders submitted yet")

    def _inspect(self):
        order_id = self.inspected_id or self.latest_id
        order = self.engine.get_order(order_id) if order_id else None
        trades = self.engine.trades
        if order is None:
            self.inspection_title.configure(text="Execution summary")
            values = [None] * len(self.execution_cards)
        else:
            report = self.reports.get(order_id)
            limit = f" at {display_amount(order.limit_price)}" if order.limit_price is not None else ""
            self.inspection_title.configure(
                text=f"{order_name(order_id)} · {order.side.title()} {order.order_type}{limit} · "
                     f"{STATUS_LABELS[order.status]} · {display_amount(order.original_quantity)} submitted"
            )
            values = [
                order.filled_quantity, order.remaining_quantity, order.cancelled_quantity,
                average_fill_price(order, executions_for(trades, order_id)),
                report.summary.slippage if report else None,
            ]
        for card, value in zip(self.execution_cards, values, strict=True):
            card.configure(text=display_amount(value))

        selected = executions_for(trades, self.inspected_id)
        self.trade_scope.configure(text=order_name(self.inspected_id) if self.inspected_id else "All orders")
        self.all_trades.configure(state="normal" if self.inspected_id else "disabled")
        self.trades.replace((
            Row(str(fill.trade_id), (
                f"#{fill.trade_id}", display_amount(fill.price), display_amount(fill.quantity),
                fill.aggressor_side.title(), order_name(fill.maker_order_id), order_name(fill.taker_order_id),
            ), BID if fill.aggressor_side == "buy" else ASK, RECENT if fill.trade_id in self.new_trades else None)
            for fill in reversed(selected)
        ), empty="No fills for this order" if self.inspected_id else "No trades yet. Matches appear here.")
        self._sync_actions()

    def _glossary(self):
        help_window = tk.Toplevel(self.root)
        help_window.title("Order book glossary")
        help_window.configure(bg=PANEL)
        content = ttk.Frame(help_window, style="Panel.TFrame", padding=14)
        content.pack(fill="both", expand=True)
        for term, description in GLOSSARY.items():
            ttk.Label(content, text=term, style="Blue.TLabel", font=("Segoe UI", 10, "bold")).pack(anchor="w")
            ttk.Label(content, text=description, style="Panel.TLabel", wraplength=420,
                      justify="left").pack(anchor="w", pady=(0, 7))
        ttk.Button(content, text="Close", command=help_window.destroy).pack(anchor="e")
        help_window.bind("<Escape>", lambda _: help_window.destroy())


def show_simulator(symbol: str) -> None:
    root = tk.Tk()
    MatchingDashboard(root, symbol)
    root.mainloop()
