"""Mouse inspection and viewport handling for workstation charts."""

from matplotlib.backend_bases import MouseButton
from matplotlib.dates import num2date

from matching_engine.widgets import MUTED, PANEL, TEXT
from orderflow.presentation import candle_at


class Navigation:
    def __init__(self, axes, *, price_axis=None):
        self.axes = tuple(axes)
        self.canvas = self.axes[0].figure.canvas
        self.price_axis = price_axis
        self.limits = None
        self.drag = None
        self.view = None
        self.crosshair = []
        self.hover_enabled = len(self.axes) > 1
        self.artists = None
        for name, callback in (
            ("scroll_event", self.zoom), ("button_press_event", self.press),
            ("button_release_event", self.release), ("motion_notify_event", self.motion),
            ("figure_leave_event", self.leave),
        ):
            self.canvas.mpl_connect(name, callback)

    def update(self, view=None):
        self.view = view
        if self.limits:
            self._set(*self.limits)
        if self.hover_enabled and self.artists is None:
            self.crosshair = [axis.axvline(axis.get_xlim()[0], color=MUTED, alpha=.6, visible=False)
                              for axis in self.axes]
            price = self.axes[0]
            self.horizontal = price.axhline(price.get_ylim()[0], color=MUTED, alpha=.6, visible=False)
            self.tooltip = price.annotate("", xy=(.01, .98), xycoords="axes fraction",
                                          va="top", fontsize=8, color=TEXT, visible=False,
                                          bbox={"facecolor": PANEL, "edgecolor": MUTED, "alpha": .96},
                                          zorder=30)
            self.artists = (*self.crosshair, self.horizontal, self.tooltip)

    def _set(self, x, y):
        self.axes[0].set_xlim(x)
        if self.price_axis is not None and y is not None:
            self.price_axis.set_ylim(y)
        self.limits = x, y

    def _current(self):
        return self.axes[0].get_xlim(), self.price_axis.get_ylim() if self.price_axis is not None else None

    def zoom(self, event):
        if event.inaxes not in self.axes or event.xdata is None:
            return
        factor = .8 if event.step > 0 else 1.25
        x, y = self._current()
        centre = event.xdata
        zoom_x = tuple(centre + (edge - centre) * factor for edge in x)
        if y is not None and event.ydata is not None:
            y = tuple(event.ydata + (edge - event.ydata) * factor for edge in y)
        if zoom_x[1] - zoom_x[0] >= (.00005 if self.hover_enabled else .5):
            self._set(zoom_x, y)
            self.canvas.draw_idle()

    def press(self, event):
        if event.button in (MouseButton.LEFT, MouseButton.MIDDLE) and event.inaxes in self.axes:
            x, y = self._current()
            self.drag = event.x, event.y, x, y, event.inaxes.bbox
            self.leave(event)

    def motion(self, event):
        if self.drag:
            sx, sy, x, y, box = self.drag
            dx = (event.x - sx) * (x[1] - x[0]) / max(1, box.width)
            if y is not None:
                dy = (event.y - sy) * (y[1] - y[0]) / max(1, box.height)
                y = y[0] - dy, y[1] - dy
            self._set((x[0] - dx, x[1] - dx), y)
            self.canvas.draw_idle()
            return
        if not self.artists or self.view is None or event.inaxes not in self.axes or event.xdata is None:
            self.leave(event)
            return
        when = num2date(event.xdata)
        row = candle_at(self.view, when)
        for line in self.crosshair:
            line.set_xdata([event.xdata, event.xdata])
            line.set_visible(True)
        self.horizontal.set_visible(event.inaxes is self.axes[0])
        if event.inaxes is self.axes[0]:
            self.horizontal.set_ydata([event.ydata, event.ydata])
        if row is None:
            label = f"{when:%H:%M:%S} UTC  ·  No candle at this time"
        else:
            candle = row.candle
            source = "Coinbase REST" if row.volume is None else "Local executions"
            status = "closed" if candle.is_closed else "active"
            base, quote = self.view.settings.symbol.split("-")
            label = (
                f"{candle.open_time:%Y-%m-%d %H:%M} UTC  ·  {source}  ·  {status}  ·  {row.coverage}\n"
                f"O {candle.open:f}  H {candle.high:f}  L {candle.low:f}  C {candle.close:f} {quote}\n"
                f"Volume {candle.volume:f} {base}"
            )
        self.tooltip.set_text(label)
        self.tooltip.set_visible(True)
        self.canvas.draw_idle()

    def leave(self, _event):
        if self.artists and any(artist.get_visible() for artist in self.artists):
            for artist in self.artists:
                artist.set_visible(False)
            self.canvas.draw_idle()

    def release(self, _event):
        self.drag = None

    def reset(self):
        self.limits = None
        self.drag = None
        self.leave(None)
