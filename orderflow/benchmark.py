"""Comparable offline replay benchmarks with optional Agg or withdrawn Tk rendering."""

import json
import platform
from dataclasses import asdict
from time import perf_counter_ns, process_time

from orderflow.analytics import Analytics
from orderflow.performance import Performance
from orderflow.recording import read_events, read_manifest


class RenderWorkload:
    """Use production chart functions at a fixed size and rotate active workspaces."""

    def __init__(self, backend):
        from matplotlib.figure import Figure
        from orderflow import plots

        self.plots = plots
        self.root = None
        if backend == "tk":
            import tkinter as tk
            from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg

            self.root = tk.Tk()
            self.root.withdraw()

            def connect(figure):
                return FigureCanvasTkAgg(figure, master=self.root)
        else:
            from matplotlib.backends.backend_agg import FigureCanvasAgg

            connect = FigureCanvasAgg

        self.figures = [Figure(figsize=(9, 5), dpi=100, layout="constrained") for _ in range(3)]
        self.canvases = [connect(figure) for figure in self.figures]
        self.axes = self.figures[0].subplots(4, 1, sharex=True)
        self.heat = plots.HeatPlot(self.figures[1])
        self.foot, self.profile = self.figures[2].subplots(1, 2)

    def draw(self, index, view):
        workspace = index % 3
        if workspace == 0:
            self.plots.overview(self.axes, view)
        elif workspace == 1:
            self.heat.draw(view)
        else:
            bar = next((row for row in reversed(view.candles) if row.volume is not None), None)
            self.plots.footprint(self.foot, bar, view)
            self.plots.profile(self.profile, view)
        self.canvases[workspace].draw()
        return ("overview", "heatmap", "footprint/profile")[workspace]

    def close(self):
        if self.root is not None:
            self.root.destroy()


def replay_benchmark(path, *, passes=3, renderer="none", every=3):
    if passes < 1 or every < 1:
        raise ValueError("Passes and sample stride must be positive")
    settings, manifest = read_manifest(path)
    render = None if renderer == "none" else RenderWorkload(renderer)
    perf = Performance()
    count = frames = trades = 0
    cpu_start = process_time()
    begin = perf_counter_ns()
    try:
        for _ in range(passes):
            analytics = Analytics(settings)
            observations = 0
            for event in read_events(path):
                start = perf_counter_ns()
                analytics.apply(event)
                perf.duration("trade analytics ms" if event.kind == "trade" else "other analytics event ms", start)
                count += 1
                if event.kind != "book":
                    continue
                observations += 1
                if observations % every:
                    continue
                start = perf_counter_ns()
                view = analytics.snapshot("REPLAY")
                perf.duration("snapshot build ms", start)
                if render is not None:
                    start = perf_counter_ns()
                    workspace = render.draw(frames, view)
                    perf.duration("chart build and draw ms", start)
                    perf.duration(f"{workspace} chart ms", start)
                frames += 1
            trades += analytics.count
    finally:
        elapsed = (perf_counter_ns() - begin) / 1e9
        cpu = process_time() - cpu_start
        if render is not None:
            render.close()
    return {
        "platform": platform.platform(), "python": platform.python_version(),
        "renderer": renderer, "product": settings.symbol, "capture_events": manifest["events"],
        "passes": passes, "book_sample_stride": every, "events": count, "trades": trades, "frames": frames,
        "wall_seconds": elapsed, "cpu_seconds": cpu, "events_per_second": count / elapsed,
        "metrics": {name: asdict(item) for name, item in perf.summary()["metrics"].items()},
    }


def format_report(report):
    return json.dumps(report, indent=2, default=asdict)
