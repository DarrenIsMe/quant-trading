"""Main-thread Matplotlib dashboard for immutable book views."""

from datetime import UTC, datetime
from textwrap import shorten
from time import monotonic

from matplotlib.patches import Rectangle
from matplotlib.text import Text
from matplotlib.ticker import MaxNLocator, ScalarFormatter

from orderbook.feed import DisplaySnapshot

BACKGROUND = "#101821"
PANEL = "#18232e"
INK = "#ecf2f8"
MUTED = "#a7bacb"
GRID = "#304353"
BID = "#52d6a1"
ASK = "#ff858c"
WARNING = "#ffcb76"
STATUS_COLORS = {
    "Connecting": "#83baff",
    "Synchronising": "#83baff",
    "Live": BID,
    "Disconnected": ASK,
    "Stale": WARNING,
    "Unavailable": ASK,
}


def _number(value, places: int = 2) -> str:
    if value is None:
        return "—"
    whole, _, fraction = f"{value:,f}".partition(".")
    fraction = fraction.rstrip("0").ljust(places, "0")
    return f"{whole}.{fraction}" if fraction else whole


def _decimal_places(value) -> int:
    return len(f"{value:f}".partition(".")[2].rstrip("0"))


def _duration(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def _connection_text(view: DisplaySnapshot, now: float, utc_now: datetime) -> tuple[str, str, str]:
    uptime, rate, age = "—", "—", "—"
    if view.connected_at is not None:
        seconds = max(0.0, now - view.connected_at)
        uptime = _duration(seconds)
        if seconds >= 1:
            rate = f"{view.messages_received / seconds:,.1f}"
    if view.last_update is not None:
        seconds = max(0.0, (utc_now - view.last_update).total_seconds())
        age = f"{seconds:.1f}s" if seconds < 60 else _duration(seconds)
    return uptime, rate, age


class OrderBookDashboard:
    def __init__(self, figure, levels: int, imbalance_levels: int) -> None:
        self._figure = figure
        self._last_view = None
        figure.set_facecolor(BACKGROUND)
        self._title = figure.text(.035, .944, "", color=INK, fontsize=26, weight="bold", va="center")
        self._status = figure.text(
            .965, .944, "", ha="right", va="center", fontsize=11, weight="bold",
            bbox={"facecolor": PANEL, "edgecolor": GRID, "boxstyle": "round,pad=.4"},
        )
        self._detail = figure.text(.035, .893, "", color=MUTED, fontsize=10)
        self._time = figure.text(.965, .893, "", ha="right", color=MUTED, fontsize=10)
        self._values = self._metric_row(
            (.035, .190, .345, .525, .680, .825),
            ("Best bid", "Best ask", "Spread", "Mid-price", f"Bid size · {levels}", f"Ask size · {levels}"),
            .841, .804,
        )
        for value, color in zip(self._values[:2], (BID, ASK), strict=True):
            value.set_color(color)
            value.set_weight("bold")
        self._health = self._metric_row(
            (.035, .190, .395), ("Connection uptime", "Messages/s · session avg", "Last update age"),
            .756, .720,
        )
        self._imbalance_label = figure.text(.575, .756, "", color=MUTED, fontsize=10)
        self._imbalance_value = figure.text(.965, .756, "—", color=INK, ha="right", fontsize=10,
                                            family="monospace", weight="bold")
        self._bar_center = .770
        self._bar_half = .195
        self._bar(.575, GRID, .390)
        self._imbalance_fill = self._bar(self._bar_center, BID, 0)
        self._bar(self._bar_center - .0007, MUTED, .0014)
        figure.text(.575, .694, "Ask-heavy", color=MUTED, fontsize=8)
        figure.text(.965, .694, "Bid-heavy", color=MUTED, fontsize=8, ha="right")
        self._imbalance_label.set_text(f"Imbalance · top {imbalance_levels}")

        layout = figure.add_gridspec(
            1, 3, left=.035, right=.965, top=.632, bottom=.093, wspace=.28, width_ratios=(1, 1, 1.8)
        )
        self._bids = self._ladder(figure.add_subplot(layout[0]), "Bids", BID, levels)
        self._asks = self._ladder(figure.add_subplot(layout[1]), "Asks", ASK, levels)
        self._depth = figure.add_subplot(layout[2])
        self._depth.set_facecolor(PANEL)
        self._depth.set_title("Cumulative depth", loc="left", color=INK, pad=12)
        self._depth.grid(color=GRID, linewidth=.6)
        self._depth.set_axisbelow(True)
        for spine in self._depth.spines.values():
            spine.set_color(GRID)
        self._depth.tick_params(colors=MUTED, labelsize=9)
        self._depth.xaxis.set_major_locator(MaxNLocator(5))
        self._depth.yaxis.set_major_locator(MaxNLocator(5))
        formatter = ScalarFormatter(useOffset=False)
        formatter.set_scientific(False)
        self._depth.xaxis.set_major_formatter(formatter)
        self._depth_bid, = self._depth.plot([], [], drawstyle="steps-post", color=BID, marker=".", label="Bid")
        self._depth_ask, = self._depth.plot([], [], drawstyle="steps-post", color=ASK, marker=".", label="Ask")
        self._legend = self._depth.legend(loc="upper center", labelcolor=INK, facecolor=PANEL, edgecolor=GRID)
        self._empty = self._depth.text(.5, .5, "", transform=self._depth.transAxes,
                                       ha="center", va="center", color=MUTED)
        self._text_sizes = [(label, label.get_fontsize()) for label in figure.findobj(match=Text)]
        figure.canvas.mpl_connect("resize_event", self._resize)
        self._resize()

    def _resize(self, event=None):
        width, height = self._figure.get_size_inches()
        scale = max(.56, min(1.35, width / 14, height / 8))
        for label, base_size in self._text_sizes:
            label.set_fontsize(base_size * scale)
        self._depth.tick_params(labelsize=9 * scale)

    def _metric_row(self, positions, labels, label_y, value_y):
        values = []
        for position, label in zip(positions, labels, strict=True):
            self._figure.text(position, label_y, label, color=MUTED, fontsize=10)
            values.append(self._figure.text(
                position, value_y, "—", color=INK, fontsize=11, family="monospace"
            ))
        return values

    def _bar(self, x, color, width):
        patch = Rectangle((x, .718), width, .016, transform=self._figure.transFigure,
                          facecolor=color, linewidth=0)
        self._figure.add_artist(patch)
        return patch

    def _update_imbalance(self, value):
        fraction = float(value) if value is not None else 0.0
        offset = self._bar_half * fraction
        self._imbalance_fill.set_x(self._bar_center + min(0, offset))
        self._imbalance_fill.set_width(abs(offset))
        self._imbalance_fill.set_facecolor(BID if fraction >= 0 else ASK)
        self._imbalance_value.set_text(f"{value:+.1%}" if value is not None else "—")

    @staticmethod
    def _ladder(axes, title, color, levels):
        axes.set_facecolor(PANEL)
        axes.set_title(title, loc="left", color=color, pad=12, weight="bold")
        axes.set_xlim(0, 1)
        axes.set_ylim(levels - .47, -1.25)
        axes.set_xticks([])
        axes.set_yticks([])
        for spine in axes.spines.values():
            spine.set_color(GRID)
        axes.text(.45, -.73, "Price", color=MUTED, va="center", ha="right", fontsize=9)
        axes.text(.96, -.73, "Quantity", color=MUTED, va="center", ha="right", fontsize=9)
        best = axes.axhspan(-.43, .43, facecolor=color, edgecolor=color, alpha=.16, visible=False)
        bars = axes.barh(range(levels), [0] * levels, height=.78, left=.02, color=color, alpha=.25)
        price_labels, quantity_labels = [], []
        row_size = min(9, 122 / levels)
        for row in range(levels):
            weight = "bold" if row == 0 else "normal"
            style = {"va": "center", "ha": "right", "family": "monospace",
                     "fontsize": row_size, "weight": weight}
            price_labels.append(axes.text(.45, row, "", color=color, **style))
            quantity_labels.append(axes.text(.96, row, "", color=INK, **style))
        return best, bars, price_labels, quantity_labels

    @staticmethod
    def _update_ladder(artists, rows, largest, price_places, quantity_places):
        best, bars, prices, quantities = artists
        best.set_visible(bool(rows))
        for index, (bar, price, quantity) in enumerate(zip(bars, prices, quantities, strict=True)):
            if index < len(rows):
                level = rows[index]
                bar.set_width(.96 * float(level.quantity / largest))
                price.set_text(_number(level.price, price_places))
                quantity.set_text(_number(level.quantity, quantity_places))
            else:
                bar.set_width(0)
                price.set_text("")
                quantity.set_text("")

    def refresh(self, view: DisplaySnapshot) -> None:
        health = _connection_text(view, monotonic(), datetime.now(UTC))
        health_changed = False
        for label, value in zip(self._health, health, strict=True):
            if label.get_text() != value:
                label.set_text(value)
                health_changed = True
        if view is self._last_view:
            if health_changed:
                self._figure.canvas.draw_idle()
            return
        self._last_view = view
        self._title.set_text(view.symbol)
        self._status.set_text(view.status.upper())
        status_color = STATUS_COLORS.get(view.status, MUTED)
        self._status.set_color(status_color)
        self._status.get_bbox_patch().set_edgecolor(status_color)
        self._detail.set_text(shorten(view.detail, width=82, placeholder="…"))
        received = "—"
        if view.last_update is not None:
            received = view.last_update.isoformat(timespec="milliseconds").replace("+00:00", "Z")
            received = received.replace("T", " ")
        self._time.set_text(f"Last book update  {received}")

        metrics = view.metrics if view.status == "Live" else None
        bids, asks = (metrics.bids, metrics.asks) if metrics else ((), ())
        rows = (*bids, *asks)
        largest = max((row.quantity for row in rows), default=1)
        price_places = max(2, max((_decimal_places(row.price) for row in rows), default=0))
        quantity_places = max(4, max((_decimal_places(row.quantity) for row in rows), default=0))
        self._update_ladder(self._bids, bids, largest, price_places, quantity_places)
        self._update_ladder(self._asks, asks, largest, price_places, quantity_places)
        self._update_imbalance(metrics.imbalance if metrics is not None else None)

        values = ["—"] * len(self._values)
        if metrics is not None:
            spread = _number(metrics.spread)
            if metrics.spread_bps is not None:
                spread += f"  /  {metrics.spread_bps:.4f} bp"
            values = [
                _number(metrics.best_bid), _number(metrics.best_ask), spread,
                _number(metrics.mid_price), _number(metrics.bid_liquidity, 4), _number(metrics.ask_liquidity, 4),
            ]
        for label, value in zip(self._values, values, strict=True):
            label.set_text(value)

        self._update_depth(view.symbol, bids, asks, bool(metrics))
        self._figure.canvas.draw_idle()

    def _update_depth(self, symbol, bids, asks, is_live):
        base, quote = symbol.split("-")
        self._depth.set_xlabel(f"Price ({quote})", color=MUTED)
        self._depth.set_ylabel(f"Quantity ({base})", color=MUTED)
        for line, rows in ((self._depth_bid, bids), (self._depth_ask, asks)):
            line.set_data([float(row.price) for row in rows], [float(row.cumulative) for row in rows])
        has_depth = bool(bids or asks)
        self._legend.set_visible(has_depth)
        self._empty.set_visible(not has_depth)
        self._empty.set_text("No resting levels" if is_live else "Book unavailable")
        self._depth.tick_params(
            labelbottom=has_depth, labelleft=has_depth, bottom=has_depth, left=has_depth
        )
        if has_depth:
            self._depth.set_autoscalex_on(True)
            self._depth.relim()
            self._depth.autoscale_view(scaley=False)
            max_depth = max(float(rows[-1].cumulative) for rows in (bids, asks) if rows)
            self._depth.set_ylim(0, max_depth * 1.1)


def show_dashboard(mailbox, levels: int, imbalance_levels: int, refresh_ms: int) -> None:
    """Run TkAgg on the main thread, with periodic reads from the feed."""
    import matplotlib

    matplotlib.use("TkAgg")
    from matplotlib import pyplot as plt

    figure = plt.figure(figsize=(14, 8))
    figure.canvas.manager.set_window_title("Coinbase Exchange Order Book")
    figure.canvas.manager.window.minsize(820, 500)
    dashboard = OrderBookDashboard(figure, levels, imbalance_levels)
    dashboard.refresh(mailbox.read())
    timer = figure.canvas.new_timer(interval=refresh_ms)

    def refresh():
        dashboard.refresh(mailbox.read())

    timer.add_callback(refresh)
    figure.canvas.mpl_connect("close_event", lambda _: timer.stop())
    timer.start()
    try:
        plt.show()
    finally:
        timer.stop()
        plt.close(figure)
