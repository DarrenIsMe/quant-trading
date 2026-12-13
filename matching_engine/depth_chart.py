"""Interactive Matplotlib view of the simulator's aggregate depth."""

from bisect import bisect_left
from decimal import Decimal, localcontext

from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator

from orderbook.book import BookMetrics

from matching_engine.demo import display_amount
from matching_engine.models import ARITHMETIC, ZERO
from matching_engine.widgets import ASK, BID, BORDER, MUTED, PANEL, TEXT

MIN_SPAN = 0.00000005


class DepthChart:
    """Draw the shared L2 projection without reading or changing engine state."""

    def __init__(self, symbol: str) -> None:
        self.base, self.quote = symbol.split("-")
        self.figure = Figure(figsize=(7, 1.8), dpi=100, layout="constrained", facecolor=PANEL)
        self.axes = self.figure.add_subplot(facecolor=PANEL)
        self.axes.set_xlabel(f"Price ({self.quote})", color=MUTED, fontsize=9)
        self.axes.set_ylabel(f"Cumulative\nquantity ({self.base})", color=MUTED, fontsize=9)
        self.axes.tick_params(colors=MUTED, labelsize=8)
        self.axes.grid(color=BORDER, alpha=0.65, linewidth=0.6)
        self.axes.set_axisbelow(True)
        for spine in self.axes.spines.values():
            spine.set_color(BORDER)
        self.axes.xaxis.set_major_locator(MaxNLocator(5))
        self.axes.yaxis.set_major_locator(MaxNLocator(4))
        self.axes.xaxis.set_major_formatter(FuncFormatter(self._price_label))

        self.bid_line, = self.axes.plot([], [], color=BID, drawstyle="steps-post", marker=".", markersize=5)
        self.ask_line, = self.axes.plot([], [], color=ASK, drawstyle="steps-post", marker=".", markersize=5)
        self.best_bid = self.axes.axvline(0, color=BID, linestyle="--", linewidth=1, visible=False)
        self.best_ask = self.axes.axvline(0, color=ASK, linestyle="--", linewidth=1, visible=False)
        self.mid_price = self.axes.axvline(0, color=MUTED, linestyle=":", linewidth=1, visible=False)
        self.empty = self.axes.text(
            .5, .5, "No resting orders", color=MUTED, ha="center", va="center",
            transform=self.axes.transAxes,
        )
        self.hover = self.axes.text(
            .02, .95, "", color=TEXT, fontsize=8, va="top", transform=self.axes.transAxes,
            bbox={"facecolor": PANEL, "edgecolor": BORDER, "alpha": 0.95, "pad": 4},
            visible=False, zorder=5,
        )
        self._origin = ZERO
        self._positions = ()
        self._levels = ()
        self._limits = (0, 1)
        self._metrics = None

    def connect_events(self) -> None:
        """Bind events after the embedding canvas has been attached."""
        canvas = self.figure.canvas
        canvas.mpl_connect("motion_notify_event", self._hover_at)
        canvas.mpl_connect("axes_leave_event", self._hide_hover)
        canvas.mpl_connect("scroll_event", self._zoom_at)

    def _offset(self, price: Decimal) -> float:
        # Subtract before converting so nearby ticks at high prices stay distinct.
        with localcontext(ARITHMETIC):
            return float(price - self._origin)

    def _price_label(self, position: float, _index=None) -> str:
        with localcontext(ARITHMETIC):
            return display_amount(self._origin + Decimal(str(position)))

    def update(self, metrics: BookMetrics) -> None:
        if metrics == self._metrics:
            return
        self._metrics = metrics
        self._origin = metrics.best_bid or metrics.best_ask or ZERO
        bids = tuple(self._offset(level.price) for level in metrics.bids)
        asks = tuple(self._offset(level.price) for level in metrics.asks)
        self.bid_line.set_data(bids, [float(level.cumulative) for level in metrics.bids])
        self.ask_line.set_data(asks, [float(level.cumulative) for level in metrics.asks])

        for line, price in (
            (self.best_bid, metrics.best_bid), (self.best_ask, metrics.best_ask),
            (self.mid_price, metrics.mid_price),
        ):
            line.set_visible(price is not None)
            if price is not None:
                x = self._offset(price)
                line.set_xdata((x, x))

        self._positions = (*reversed(bids), *asks)
        self._levels = tuple((side, level) for side, levels in (
            ("Bid", reversed(metrics.bids)), ("Ask", metrics.asks),
        ) for level in levels)
        has_depth = bool(self._positions)
        self.empty.set_visible(not has_depth)
        self.hover.set_visible(False)
        self.axes.tick_params(
            axis="x", bottom=has_depth, labelbottom=has_depth,
        )
        self.axes.tick_params(axis="y", left=has_depth, labelleft=has_depth)
        self.axes.yaxis.get_offset_text().set_visible(has_depth)
        if has_depth:
            low, high = self._positions[0], self._positions[-1]
            padding = max(MIN_SPAN, (high - low) * .08)
            if high == low:
                padding = max(padding, min(1.0, float(self._origin) * .002))
            self._limits = (max(-float(self._origin), low - padding), high + padding)
            self.axes.set_ylim(0, float(max(metrics.bid_liquidity, metrics.ask_liquidity)) * 1.12)
        else:
            self._limits = (0, 1)
            self.axes.set_ylim(0, 1)
        self.reset_zoom()

    def reset_zoom(self) -> None:
        self.axes.set_xlim(*self._limits)
        self.figure.canvas.draw_idle()

    def _hover_at(self, event) -> None:
        if event.inaxes is not self.axes or event.xdata is None or not self._positions:
            self._hide_hover()
            return

        index = bisect_left(self._positions, event.xdata)
        if index == len(self._positions) or (
            index > 0 and event.xdata - self._positions[index - 1] <= self._positions[index] - event.xdata
        ):
            index -= 1
        side, level = self._levels[index]
        text = (f"{side} {display_amount(level.price)} {self.quote}  •  "
                f"Cumulative {display_amount(level.cumulative)} {self.base}")
        if self.hover.get_text() != text or not self.hover.get_visible():
            self.hover.set_text(text)
            self.hover.set_visible(True)
            self.figure.canvas.draw_idle()

    def _hide_hover(self, _event=None) -> None:
        if self.hover.get_visible():
            self.hover.set_visible(False)
            self.figure.canvas.draw_idle()

    def _zoom_at(self, event) -> None:
        if event.inaxes is not self.axes or event.xdata is None or not event.step or not self._positions:
            return

        left, right = self.axes.get_xlim()
        start, end = self._limits
        factor = .8 if event.step > 0 else 1.25
        left = max(start, event.xdata + (left - event.xdata) * factor)
        right = min(end, event.xdata + (right - event.xdata) * factor)
        if right - left >= MIN_SPAN:
            self.axes.set_xlim(left, right)
            self.figure.canvas.draw_idle()
