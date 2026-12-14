"""Dark Matplotlib renderers for read-only order flow snapshots."""

from datetime import UTC, timedelta

from bisect import bisect_right

import numpy as np
from matplotlib import rc_context
from matplotlib.collections import LineCollection, PolyCollection
from matplotlib.colors import LinearSegmentedColormap, PowerNorm, to_rgba
from matplotlib.dates import AutoDateLocator, ConciseDateFormatter, date2num
from matplotlib.patches import Patch, Rectangle

from matching_engine.widgets import ASK, BID, BLUE, BORDER, MUTED, PANEL, TEXT
from market_data.models import interval_delta
from orderbook.book import OrderBook

from orderflow.heatmap import heat_grid
from orderflow.presentation import cvd_points

HISTORY = "#8398aa"
MISSING = "#69717e"
STALE = "#493754"
OUTSIDE = "#111a28"


def style_axes(axes, title, *, y="", x=""):
    axes.clear()
    axes.set_facecolor(PANEL)
    axes.set_title(title, loc="left", color=TEXT, fontsize=10, pad=5)
    axes.set_ylabel(y, color=MUTED, fontsize=8)
    axes.set_xlabel(x, color=MUTED, fontsize=8)
    axes.tick_params(colors=MUTED, labelsize=8)
    axes.grid(color=BORDER, alpha=.55, linewidth=.6)
    axes.set_axisbelow(True)
    for spine in axes.spines.values():
        spine.set_color(BORDER)


def fixed_layout(figure, **margins):
    """Set fractional margins once so each data refresh can skip layout solving."""
    if figure.get_layout_engine() is not None:
        with rc_context({"figure.autolayout": False, "figure.constrained_layout.use": False}):
            figure.set_layout_engine(None)
        figure.subplots_adjust(**margins)


def notice(axes, text):
    axes.text(.5, .5, text, transform=axes.transAxes, ha="center", va="center", color=MUTED, fontsize=9)
    axes.set_xticks([])
    axes.set_yticks([])


def utc_axis(axes):
    locator = AutoDateLocator(tz=UTC, minticks=3, maxticks=7)
    axes.xaxis.set_major_locator(locator)
    axes.xaxis.set_major_formatter(ConciseDateFormatter(locator, tz=UTC))


def _rectangles(axes, artists, rows):
    for i, (x, y, width, height, color) in enumerate(rows):
        if i == len(artists):
            bar = Rectangle((0, 0), 0, 0, linewidth=0)
            axes.add_patch(bar)
            artists.append(bar)
        bar = artists[i]
        bar.set_bounds(x, y, width, height)
        bar.set_facecolor(color)
        bar.set_visible(True)
    for bar in artists[len(rows):]:
        bar.set_visible(False)


class OverviewArtists:
    """Keep axes and artists through refreshes; update only their data."""

    def __init__(self, axes, view):
        self.axes = axes
        self.symbol = view.settings.symbol
        price, volume, delta, cvd = axes
        fixed_layout(price.figure, left=.12, right=.98, bottom=.10, top=.93, hspace=.50)
        base, quote = view.settings.symbol.split("-")
        style_axes(price, "Price · blue shading = REST history", y=quote)
        style_axes(volume, "Executed size", y=base)
        style_axes(delta, "Candle delta", y=base)
        style_axes(cvd, "Session CVD", y=base, x="UTC")
        utc_axis(cvd)
        for axis in (price, volume, delta):
            axis.tick_params(labelbottom=False)
        self.wicks = LineCollection([], linewidths=.9)
        self.doji = LineCollection([], linewidths=1.5)
        price.add_collection(self.wicks)
        price.add_collection(self.doji)
        self.bodies, self.volumes, self.deltas = [], [], []
        self.active, = price.plot([], [], "o", markerfacecolor="none", markeredgecolor=BLUE,
                                  markersize=6, linestyle="none")
        self.cvd_line, = cvd.plot([], [], color=BLUE, linewidth=1.3, marker=".", markersize=3)
        self.cvd_latest, = cvd.plot([], [], color=BLUE, marker="o", markersize=4, linestyle="none")
        delta.axhline(0, color=MUTED, linewidth=.6)
        self.shading = {}
        for axis in axes:
            for key, color, alpha in (("history", BLUE, .12), ("uncertain", "#b38650", .19), ("missing", MISSING, .20)):
                area = PolyCollection([], facecolors=color, edgecolors="none", alpha=alpha,
                                      transform=axis.get_xaxis_transform(), zorder=.5)
                axis.add_collection(area)
                self.shading[axis, key] = area
        self.messages = [axis.text(.5, .5, "", transform=axis.transAxes, ha="center", va="center",
                                   color=MUTED, fontsize=8) for axis in axes]

    def update(self, view):
        price, volume, delta, cvd = self.axes
        if self.symbol != view.settings.symbol:
            self.symbol = view.settings.symbol
            base, quote = self.symbol.split("-")
            price.set_ylabel(quote, color=MUTED, fontsize=8)
            for axis in (volume, delta, cvd):
                axis.set_ylabel(base, color=MUTED, fontsize=8)
        width = interval_delta(view.settings.interval).total_seconds() / 86_400
        rows = view.candles
        draws = [[], [], []]
        wicks, doji, wick_colors, doji_colors = [], [], [], []
        active_x, active_y = [], []
        windows = {"history": [], "uncertain": [], "missing": []}
        opening_times = date2num([row.candle.open_time for row in rows])
        for index, (start, row) in enumerate(zip(opening_times, rows, strict=True)):
            candle = row.candle
            x = start + width / 2
            opening, closing, low, high = map(float, (candle.open, candle.close, candle.low, candle.high))
            color = BID if closing >= opening else ASK
            wicks.append(((x, low), (x, high)))
            wick_colors.append(color)
            if opening == closing:
                doji.append(((x - width * .31, opening), (x + width * .31, opening)))
                doji_colors.append(color)
            else:
                draws[0].append((x - width * .31, min(opening, closing), width * .62, abs(closing - opening), color))
            draws[1].append((x - width * .32, 0, width * .64, float(candle.volume), color))
            if row.volume is None:
                windows["history"].append((start, start + width))
            else:
                if not candle.is_closed:
                    active_x.append(x)
                    active_y.append(closing)
                if row.coverage != "verified":
                    windows["uncertain"].append((start, start + width))
                value = float(row.volume.delta)
                draws[2].append((x - width * .32, 0, width * .64, value, BID if value >= 0 else ASK))
            if index and start - opening_times[index - 1] > width * 1.5:
                windows["missing"].append((opening_times[index - 1] + width, start))

        self.wicks.set_segments(wicks)
        self.wicks.set_color(wick_colors)
        self.doji.set_segments(doji)
        self.doji.set_color(doji_colors)
        self.active.set_data(active_x, active_y)
        for axis, artists, values in zip((price, volume, delta), (self.bodies, self.volumes, self.deltas),
                                         draws, strict=True):
            _rectangles(axis, artists, values)
        for (axis, key), area in self.shading.items():
            spans = windows[key] if key != "history" or axis in (price, volume) else ()
            area.set_verts([[(left, 0), (left, 1), (right, 1), (right, 0)] for left, right in spans])

        points = cvd_points(view)
        xs = date2num([time for time, _ in points])
        ys = [float(value) if value is not None else np.nan for _, value in points]
        self.cvd_line.set_data(xs, ys)
        self.cvd_latest.set_data(xs[-1:], ys[-1:])
        range_x = [*opening_times, *xs]
        if range_x:
            self.axes[-1].set_xlim(min(range_x) - width * .08, max(range_x) + width * 1.08)
        else:
            self.axes[-1].set_xlim(0, 1)
        if rows:
            low = min(float(row.candle.low) for row in rows)
            high = max(float(row.candle.high) for row in rows)
            gap = max((high - low) * .08, abs(high) * .00001, 1e-8)
            price.set_ylim(low - gap, high + gap)
            volume.set_ylim(0, max(max(float(row.candle.volume) for row in rows) * 1.1, 1e-8))
        if draws[2]:
            low, high = min(value[3] for value in draws[2]), max(value[3] for value in draws[2])
            margin = max((max(0, high) - min(0, low)) * .12, 1e-8)
            delta.set_ylim(min(0, low) - margin, max(0, high) + margin)
        if points:
            finite = [value for value in ys if np.isfinite(value)]
            low, high = min(finite), max(finite)
            margin = max((high - low) * .12, abs(high) * .04, 1e-8)
            cvd.set_ylim(low - margin, high + margin)
        for label, visible, text in zip(
            self.messages, (not rows, not rows, not draws[2], not points),
            ("Waiting for trades or exchange candles", "Volume appears with candles", "Waiting for classified executions",
             "CVD unavailable when coverage is broken · reset to start a new session" if view.gaps else "Waiting for a trade baseline"),
            strict=True,
        ):
            label.set_text(text)
            label.set_visible(visible)


def overview(axes, view):
    artist = getattr(axes[0], "_flow_overview", None)
    if artist is None:
        artist = axes[0]._flow_overview = OverviewArtists(axes, view)
    artist.update(view)


def depth(axes, view):
    base, quote = view.settings.symbol.split("-")
    fixed_layout(axes.figure, left=.17, right=.95, bottom=.14, top=.91)
    style_axes(axes, "Sampled depth", y=f"Cumulative {base}", x=quote)
    if not view.books or view.books[-1].status != "live" or view.connection != "Live":
        notice(axes, "Waiting for a fresh L2 sample")
        return
    sample = view.books[-1]
    book = OrderBook()
    book.load_snapshot(sample.bids, sample.asks)
    metrics = book.metrics(max(1, len(sample.bids), len(sample.asks)), min(10, view.settings.heat_depth))
    if not metrics.bids and not metrics.asks:
        notice(axes, "No resting levels in the sample")
        return
    for levels, color in ((metrics.bids, BID), (metrics.asks, ASK)):
        axes.step([float(row.price) for row in levels], [float(row.cumulative) for row in levels],
                  where="post", marker=".", markersize=3, color=color)
    result = f"{metrics.imbalance:+.1%}" if metrics.imbalance is not None else "—"
    axes.text(.02, .97, f"Top {min(10, view.settings.heat_depth)} book imbalance: {result}",
              transform=axes.transAxes, va="top", fontsize=8, color=MUTED)


def footprint(axes, row, view):
    base, quote = view.settings.symbol.split("-")
    fixed_layout(axes.figure, left=.14, right=.97, bottom=.20, top=.92, wspace=.55)
    style_axes(axes, "Footprint · sell left, buy right", y=f"Price bucket ({quote})")
    if row is None or row.volume is None:
        notice(axes, "No classified footprint for this candle")
        return
    if row.footprint is None:
        notice(axes, "Footprint unavailable · bucket retention exceeded")
        return
    levels = list(row.footprint)
    close = row.candle.close
    if len(levels) > 28:
        levels = sorted(sorted(levels, key=lambda item: (abs(item[0] - close), item[0]))[:28])
    maximum = max(max(item.buy, item.sell) for _, item in levels)
    for i, (_, item) in enumerate(levels):
        for j, (size, color) in enumerate(((item.sell, ASK), (item.buy, BID))):
            axes.add_patch(Rectangle((j - .49, i - .48), .98, .96, color=color,
                                     alpha=.10 + .57 * float(size / maximum), linewidth=0))
            axes.text(j, i, f"{size:.8g}", ha="center", va="center", color=TEXT, fontsize=7)
        axes.text(2, i, f"{item.imbalance:+.0%}", ha="center", va="center",
                  color=BID if item.delta > 0 else ASK if item.delta < 0 else MUTED, fontsize=7)
    axes.set_xlim(-.5, 2.5)
    axes.set_ylim(-.5, len(levels) - .5)
    axes.set_xticks([0, 1, 2], [f"Sell {base}", f"Buy {base}", "Imbalance"])
    axes.set_yticks(range(len(levels)), [str(price) for price, _ in levels], fontsize=7)
    axes.grid(False)
    if len(levels) < len(row.footprint):
        axes.set_xlabel(f"{len(levels)} of {len(row.footprint)} buckets near the close", color=MUTED, fontsize=8)


def footprint_window(axes, rows, view):
    """Show recent candles on one actual price axis, with aggressor volume either side."""
    base, quote = view.settings.symbol.split("-")
    fixed_layout(axes.figure, left=.14, right=.97, bottom=.20, top=.92, wspace=.55)
    style_axes(axes, "Footprint · aggressor sell left, buy right", y=f"Price ({quote})")
    if not rows:
        notice(axes, "Waiting for locally classified executions")
        return

    width = float(view.settings.bucket)
    levels = [tuple(sorted(sorted(row.footprint or (),
                                 key=lambda item: abs(item[0] - row.candle.close))[:12])) for row in rows]
    largest = max((max(volume.buy, volume.sell) for group in levels for _, volume in group), default=1)
    ticks = []
    for index, (row, group) in enumerate(zip(rows, levels, strict=True)):
        candle = row.candle
        o, h, low, c = map(float, (candle.open, candle.high, candle.low, candle.close))
        colour = BID if c >= o else ASK
        axes.vlines(index, low, h, color=colour, linewidth=1.3)
        axes.add_patch(Rectangle((index - .055, min(o, c)), .11, abs(c - o),
                                 facecolor=colour, edgecolor=colour, linewidth=1.4))
        if c == o:
            axes.hlines(c, index - .055, index + .055, color=colour, linewidth=2)
        for price, volume in group:
            y = float(price) + width / 2
            for offset, size, side_colour in ((-.27, volume.sell, ASK), (.27, volume.buy, BID)):
                dominant = size > 0 and abs(volume.imbalance) >= .60 and size == max(volume.sell, volume.buy)
                axes.add_patch(Rectangle((index + offset - .205, y - width * .42), .41, width * .84,
                                         color=side_colour, alpha=.13 + .62 * float(size / largest),
                                         linewidth=0))
                axes.text(index + offset, y, f"{size:.4g}", ha="center", va="center",
                          fontsize=7, color=TEXT, weight="bold" if dominant else "normal", clip_on=True)
        suffix = "*" if row.coverage != "verified" or not row.footprint or len(row.footprint) > len(group) else ""
        ticks.append(f"{candle.open_time:%m-%d %H:%M}{suffix}\n"
                     f"Δ {row.volume.delta:.4g}\nV {row.volume.total:.4g}")
    axes.set_xticks(range(len(rows)), ticks)
    axes.set_xlim(-.55, len(rows) - .45)
    axes.margins(y=.08)
    axes.autoscale_view(scalex=False)
    axes.set_xlabel(f"UTC · Δ and V in {base} · * partial, unavailable or clipped buckets",
                    fontsize=8, color=MUTED)
    minimum, maximum = axes.get_ylim()
    low = min(float(row.candle.low) for row in rows)
    high = max(float(row.candle.high) for row in rows)
    axes.set_ylim(min(minimum, low - width), max(maximum, high + width))


def profile(axes, view):
    base, quote = view.settings.symbol.split("-")
    fixed_layout(axes.figure, left=.18, right=.98, bottom=.15, top=.92)
    seconds = view.settings.profile_seconds
    window = f"{seconds}s rolling window"
    if view.at is not None:
        end = max(view.at, view.last_trade.trade.timestamp) if view.last_trade else view.at
        start = end - timedelta(seconds=seconds)
        window += f" · {start:%H:%M:%S}–{end:%H:%M:%S} UTC"
    style_axes(axes, f"Executed profile · {view.profile.coverage}", y=f"Price ({quote})",
               x=f"Executed {base}")
    axes.text(.02, .98, window, transform=axes.transAxes, fontsize=7, color=MUTED, va="top")
    rows = view.profile.levels
    if not rows:
        notice(axes, "No trades in the profile lookback")
        return
    if len(rows) > 150:
        rows = sorted(sorted(rows, key=lambda item: (-item[1].total, item[0]))[:150])
    bucket_width = float(view.settings.bucket)
    y = [float(price) + bucket_width / 2 for price, _ in rows]
    sells, buys = [float(item.sell) for _, item in rows], [float(item.buy) for _, item in rows]
    height = bucket_width * .88
    axes.barh(y, sells, height=height, color=ASK, alpha=.8)
    axes.barh(y, buys, left=sells, height=height, color=BID, alpha=.8)
    poc = axes.axhline(float(view.profile.poc), color=BLUE, linewidth=1.5, linestyle="--",
                      label=f"POC {view.profile.poc:f} {quote} · start of busiest bucket")
    legend = axes.legend(handles=[poc], loc="upper right", bbox_to_anchor=(1, .92), fontsize=7, facecolor=PANEL,
                         edgecolor=BORDER, labelcolor=TEXT)
    legend.set_zorder(8)
    if len(rows) < len(view.profile.levels):
        axes.text(.02, .02, "Showing the 150 largest buckets", transform=axes.transAxes, color=MUTED, fontsize=8)


class HeatPlot:
    """Keep heatmap artists and colourbar alive across updates."""

    def __init__(self, figure):
        self.figure = figure
        self.axes, self.scale = figure.subplots(1, 2, gridspec_kw={"width_ratios": [1, .045]})
        fixed_layout(figure, left=.13, right=.85, bottom=.14, top=.91, wspace=.20)
        self.viewport = None
        self.drag = None
        self.follow_live = True
        self.on_follow = lambda value: None
        self.view = None
        self._grid = None
        self._times = ()
        self._base = ""
        style_axes(self.axes, "Sampled resting liquidity · UTC")
        self.axes.grid(False)
        palette = LinearSegmentedColormap.from_list(
            "depth", ("#203952", "#257a8c", "#ffca75")
        ).with_extremes(bad=OUTSIDE)
        self.image = self.axes.imshow([[0.]], aspect="auto", origin="lower", interpolation="nearest",
                                      cmap=palette, norm=PowerNorm(.45, vmin=0, vmax=1))
        self.masks = self.axes.imshow(np.zeros((1, 1, 4)), aspect="auto", origin="lower", interpolation="nearest")
        self.colorbar = figure.colorbar(self.image, cax=self.scale)
        self.colorbar.ax.tick_params(colors=MUTED, labelsize=8)
        self.line, = self.axes.plot([], [], color=TEXT, linewidth=.8, zorder=4)
        self.price_points = self.axes.scatter([], [], color=TEXT, s=4, zorder=4)
        self.axes.legend(handles=[
            Patch(color=TEXT, label="Last execution"), Patch(color=OUTSIDE, label="Unobserved"),
            Patch(color=MISSING, label="Missing sample"), Patch(color=STALE, label="Stale"),
            Patch(color="#203952", label="Observed zero"),
        ], loc="upper left", frameon=True, facecolor=PANEL, labelcolor=TEXT, fontsize=7, ncols=2)
        self._message = self.axes.text(.5, .5, "Waiting for observed L2 liquidity", transform=self.axes.transAxes,
                                       ha="center", va="center", color=MUTED, fontsize=9)
        self._hover = self.axes.text(
            .02, .02, "", transform=self.axes.transAxes, color=TEXT, fontsize=8,
            bbox={"facecolor": PANEL, "edgecolor": BORDER, "alpha": .9, "pad": 3}, visible=False, zorder=6,
        )
        utc_axis(self.axes)

    def bind(self):
        for event, callback in (
            ("scroll_event", self.zoom), ("button_press_event", self.press),
            ("button_release_event", self.release), ("motion_notify_event", self.pan),
            ("figure_leave_event", self.leave),
        ):
            self.figure.canvas.mpl_connect(event, callback)

    def draw(self, view):
        self.view = view
        base, quote = view.settings.symbol.split("-")
        grid = self._grid = heat_grid(view.books, view.settings)
        has_book = bool(grid.prices)
        has_slots = bool(grid.columns)
        self.scale.set_visible(has_book)
        for artist in (self.image, self.line, self.price_points):
            artist.set_visible(has_book)
        self.masks.set_visible(has_slots)
        self._message.set_visible(not has_book)
        self.axes.tick_params(labelbottom=has_slots, labelleft=has_book, bottom=has_slots, left=has_book)
        self.axes.legend_.set_visible(has_slots)
        self.axes.set_ylabel(f"Price ({quote})" if has_book else "", color=MUTED, fontsize=8)
        self._times = date2num([column.time for column in grid.columns])
        if not has_slots:
            self.viewport = None
            self._hover.set_visible(False)
            return
        if self._base != base:
            self.colorbar.set_label(f"Resting {base} · P98 saturation", fontsize=8, color=MUTED)
            self._base = base
        step = view.settings.heat_seconds / 86_400
        x = self._times
        lower, upper = (float(grid.prices[0]), float(grid.prices[-1] + view.settings.bucket)) if has_book else (0, 1)
        extent = (x[0], x[-1] + step, lower, upper)
        if has_book:
            values = np.array([column.amounts for column in grid.columns], dtype=float).T
            positive = values[np.isfinite(values) & (values > 0)]
            saturation = float(np.percentile(positive, 98)) if positive.size else 1.0
            self.image.set_data(values)
            self.image.set_extent(extent)
            self.image.set_clim(0, saturation)
        self.masks.set_data(np.array([[
            to_rgba(MISSING if col.state == "missing" else STALE if col.state == "stale" else "none")
            for col in grid.columns
        ]]))
        self.masks.set_extent(extent)
        trades = np.array([
            float(col.last_price) if col.state == "live" and col.last_price is not None else np.nan
            for col in grid.columns
        ])
        self.line.set_data(x + step / 2, trades)
        self.price_points.set_offsets(np.column_stack((x + step / 2, trades)))
        if self.follow_live or self.viewport is None:
            self.axes.set_xlim(*extent[:2])
            self.axes.set_ylim(*extent[2:])
        else:
            self.axes.set_xlim(*self.viewport[0])
            self.axes.set_ylim(*self.viewport[1])

    def set_follow(self, value):
        self.follow_live = bool(value)
        self.viewport = None if value else (self.axes.get_xlim(), self.axes.get_ylim())
        self.on_follow(self.follow_live)
        if value and self.view is not None:
            self.draw(self.view)
            self.figure.canvas.draw_idle()

    def _set(self, x, y):
        self.follow_live = False
        self.on_follow(False)
        self.viewport = x, y
        self.axes.set_xlim(*x)
        self.axes.set_ylim(*y)
        self.figure.canvas.draw_idle()

    def zoom(self, event):
        if event.inaxes is self.axes and self.scale.get_visible() and event.xdata is not None and event.ydata is not None:
            factor = .8 if event.step > 0 else 1.25
            self._set(
                tuple(event.xdata + (p - event.xdata) * factor for p in self.axes.get_xlim()),
                tuple(event.ydata + (p - event.ydata) * factor for p in self.axes.get_ylim()),
            )

    def press(self, event):
        if event.inaxes is self.axes and event.button in (1, 2) and self.scale.get_visible():
            self.drag = event.x, event.y, self.axes.get_xlim(), self.axes.get_ylim()

    def pan(self, event):
        if self.drag:
            start_x, start_y, x, y = self.drag
            dx = (start_x - event.x) * (x[1] - x[0]) / self.axes.bbox.width
            dy = (start_y - event.y) * (y[1] - y[0]) / self.axes.bbox.height
            self._set(tuple(p + dx for p in x), tuple(p + dy for p in y))
        else:
            self.hover(event)

    def hover(self, event):
        text = ""
        if len(self._times) and event.inaxes is self.axes and event.xdata is not None and event.ydata is not None:
            grid = self._grid
            x = bisect_right(self._times, event.xdata) - 1
            y = bisect_right(grid.prices, event.ydata) - 1
            span = self.view.settings.heat_seconds / 86_400
            if 0 <= x < len(self._times) and event.xdata < self._times[x] + span:
                column = grid.columns[x]
                observed = (f" (captured {column.observed_at:%H:%M:%S.%f}"[:-3] + ")") if column.observed_at else ""
                if not grid.prices:
                    text = f"{column.time:%H:%M:%S} UTC{observed} · {column.state}"
                elif 0 <= y < len(grid.prices) and event.ydata < float(grid.prices[y] + self.view.settings.bucket):
                    price = grid.prices[y]
                    quantity = column.amounts[y]
                    state = (column.state if column.state != "live" else
                             "unobserved" if quantity is None else "observed zero" if not quantity else "observed")
                    size = f" · {quantity} {self._base} resting" if quantity is not None else ""
                    text = (f"{column.time:%H:%M:%S} UTC{observed} · [{price}, {price + self.view.settings.bucket})"
                            f" · {state}{size}")
        if text != self._hover.get_text() or self._hover.get_visible() != bool(text):
            self._hover.set_text(text)
            self._hover.set_visible(bool(text))
            self.figure.canvas.draw_idle()

    def leave(self, _event):
        if self._hover.get_visible():
            self._hover.set_visible(False)
            self.figure.canvas.draw_idle()

    def release(self, _event):
        self.drag = None

    def reset(self):
        self.set_follow(True)
