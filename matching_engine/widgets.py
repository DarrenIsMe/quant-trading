"""Dark-themed Tk controls for the matching dashboard."""

from dataclasses import dataclass
import tkinter as tk
from tkinter import ttk

BACKGROUND = "#101821"
PANEL = "#18232e"
ROW_ALT = "#1b2835"
INPUT = "#111d29"
BORDER = "#304353"
TEXT = "#ecf2f8"
MUTED = "#a7bacb"
BLUE = "#8cc6ff"
BID = "#52d6a1"
ASK = "#ff858c"
AMBER = "#ffca75"
TRACK = "#2c3d4e"

BODY = ("Segoe UI", 10)
SMALL = ("Segoe UI", 9)
MONO = ("Consolas", 11, "bold")


def apply_theme(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background=BACKGROUND, foreground=TEXT, font=BODY)
    style.configure("TFrame", background=BACKGROUND)
    style.configure("TLabel", background=BACKGROUND, foreground=TEXT)
    style.configure("Panel.TFrame", background=PANEL)
    for name, color in (("Panel", TEXT), ("Muted", MUTED), ("Bid", BID), ("Ask", ASK), ("Blue", BLUE)):
        style.configure(f"{name}.TLabel", background=PANEL, foreground=color)
    style.configure("Badge.TLabel", background="#233d55", foreground=BLUE, padding=(9, 3))
    style.configure("Book.TNotebook", background=BACKGROUND, borderwidth=0, tabmargins=(0, 0, 0, 0))
    style.configure("Book.TNotebook.Tab", background=INPUT, foreground=MUTED,
                    padding=(10, 4), font=SMALL)
    style.map("Book.TNotebook.Tab", background=[("selected", PANEL), ("active", ROW_ALT)],
              foreground=[("selected", TEXT)])
    style.configure("TButton", borderwidth=0, relief="flat", padding=(9, 5), background="#243647",
                    foreground=TEXT, focusthickness=1, focuscolor=BLUE)
    style.map("TButton", background=[("disabled", PANEL), ("active", "#324b61")],
              foreground=[("disabled", "#8295a7")])
    for name, background, hover, foreground in (
        ("Buy", "#215342", "#286b54", BID),
        ("Sell", "#542f3a", "#6b3744", ASK),
        ("Selected", "#294962", "#365c78", BLUE),
        ("Primary", "#225889", "#2b6da4", TEXT),
    ):
        style.configure(f"{name}.TButton", background=background, foreground=foreground)
        style.map(f"{name}.TButton", background=[("disabled", PANEL), ("active", hover)],
                  foreground=[("disabled", "#8295a7")])
    style.configure("TEntry", fieldbackground=INPUT, foreground=TEXT, insertcolor=TEXT,
                    bordercolor=BORDER, lightcolor=BORDER, darkcolor=BORDER, padding=(6, 4))
    style.map("TEntry", fieldbackground=[("disabled", PANEL)], foreground=[("disabled", MUTED)])
    style.configure("TCombobox", fieldbackground=INPUT, foreground=TEXT, arrowcolor=MUTED,
                    background=INPUT, bordercolor=BORDER, padding=(6, 3))
    style.map("TCombobox", fieldbackground=[("readonly", INPUT)], selectbackground=[("readonly", INPUT)],
              selectforeground=[("readonly", TEXT)])
    for part, value in (("background", INPUT), ("foreground", TEXT), ("selectBackground", "#31516a")):
        root.option_add(f"*TCombobox*Listbox.{part}", value)
    style.configure("Treeview", background=PANEL, fieldbackground=PANEL, foreground=TEXT,
                    rowheight=27, borderwidth=0, font=("Segoe UI", 9))
    style.map("Treeview", background=[("selected", "#355871")], foreground=[("selected", TEXT)])
    style.configure("Treeview.Heading", background="#243647", foreground=MUTED, font=SMALL,
                    padding=(5, 5), borderwidth=0, relief="flat")
    style.map("Treeview.Heading", background=[("active", "#2c4256")])
    style.configure("Vertical.TScrollbar", background=BORDER, troughcolor=PANEL, borderwidth=0,
                    arrowcolor=MUTED, darkcolor=BORDER, lightcolor=BORDER, arrowsize=10, width=11)
    root.configure(bg=BACKGROUND)


class Hints:
    """Show contextual help after the pointer pauses over a control or heading."""

    def __init__(self, root):
        self.root = root
        self.pending = None
        self.window = None
        self.target = None

    def bind(self, widget, message):
        def motion(event):
            text = message(event) if callable(message) else message
            target = (widget, text) if text else None
            if target == self.target:
                return
            self.hide()
            self.target = target
            if text:
                self.pending = self.root.after(500, self._show, text, event.x_root, event.y_root)
        widget.bind("<Motion>", motion, add="+")
        widget.bind("<Leave>", lambda _: self.hide(), add="+")
        widget.bind("<ButtonPress>", lambda _: self.hide(), add="+")

    def hide(self):
        self.target = None
        if self.pending is not None:
            self.root.after_cancel(self.pending)
            self.pending = None
        if self.window is not None:
            self.window.destroy()
            self.window = None

    def _show(self, message, x, y):
        self.pending = None
        self.window = tk.Toplevel(self.root)
        self.window.wm_overrideredirect(True)
        self.window.wm_attributes("-topmost", True)
        tk.Label(self.window, text=message, bg=INPUT, fg=TEXT, font=SMALL, justify="left",
                 wraplength=270, padx=9, pady=6, highlightthickness=1,
                 highlightbackground=BORDER).pack()
        self.window.update_idletasks()
        x = min(x + 12, self.root.winfo_screenwidth() - self.window.winfo_reqwidth() - 10)
        y = min(y + 18, self.root.winfo_screenheight() - self.window.winfo_reqheight() - 10)
        self.window.geometry(f"+{max(0, x)}+{max(0, y)}")


@dataclass(frozen=True)
class Row:
    key: str
    values: tuple
    tone: str = TEXT
    highlight: str | None = None
    bar: tuple[tuple[str, int], ...] = ()


class Table(ttk.Frame):
    """Native selectable rows with small images for the quantity bar column."""

    BAR_WIDTH = 46

    def __init__(self, parent, columns, hints, *, bar_title=None, selectmode="browse", bar_help=None):
        super().__init__(parent, style="Panel.TFrame")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)
        self.images = []
        self.tree = ttk.Treeview(self, columns=[name for name, _, _, _ in columns],
                                 show="tree headings" if bar_title else "headings",
                                 height=2, selectmode=selectmode)
        self.tree.column("#0", width=62, minwidth=58, stretch=False)
        self.tree.heading("#0", text=bar_title or "")
        tips = {"#0": bar_help or (
            "Green is filled, blue is still open, and red is cancelled. The whole bar is the original order size."
            if bar_title == "Progress" else "Order size relative to the largest resting order across both ladders."
        )}
        for name, width, anchor, tip in columns:
            self.tree.heading(name, text=name, anchor=anchor)
            self.tree.column(name, width=width, minwidth=width, anchor=anchor)
            tips[name] = tip

        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.empty = ttk.Label(self, style="Muted.TLabel", font=SMALL)

        def heading_hint(event):
            if self.tree.identify_region(event.x, event.y) == "heading":
                column = self.tree.identify_column(event.x)
                return tips.get(self.tree.column(column, "id"))
            return None
        hints.bind(self.tree, heading_hint)

    def replace(self, rows, *, empty, selected=None):
        children = self.tree.get_children()
        if children:
            self.tree.delete(*children)
        self.images.clear()
        count = 0
        for index, row in enumerate(rows):
            count += 1
            background = row.highlight or (ROW_ALT if index % 2 else PANEL)
            tag = f"{row.tone}/{background}"
            self.tree.tag_configure(tag, foreground=row.tone, background=background)
            image = ""
            if row.bar:
                image = tk.PhotoImage(master=self.tree, width=self.BAR_WIDTH, height=7)
                image.put(TRACK, to=(0, 0, self.BAR_WIDTH, 7))
                edge = 0
                for color, width in row.bar:
                    if width:
                        image.put(color, to=(edge, 0, edge + width, 7))
                    edge += width
                self.images.append(image)
            self.tree.insert("", "end", iid=row.key, values=row.values, tags=(tag,), image=image)
        if selected is not None and self.tree.exists(selected):
            self.tree.selection_set(selected)
            self.tree.see(selected)
        if count:
            self.empty.place_forget()
        else:
            self.empty.configure(text=empty)
            self.empty.place(relx=.5, rely=.60, anchor="center")
