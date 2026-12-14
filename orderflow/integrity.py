"""Deduplicate trade IDs, hold gaps, and bound recent recovery state."""

from collections import OrderedDict

from orderflow.models import ReceivedTrade


class TradeSequence:
    """One product and a contiguous committed ID watermark."""

    def __init__(self, symbol, capacity):
        self.symbol = symbol
        self.capacity = capacity
        self.cursor = None
        self.target = None
        self.pending: dict[int, ReceivedTrade] = {}
        self.recent: OrderedDict[int, ReceivedTrade] = OrderedDict()

    def anchor(self, trade_id):
        if self.cursor is None:
            self.cursor = trade_id
            self.pending = {key: item for key, item in self.pending.items() if key > trade_id}
            self.target = max(self.pending, default=trade_id)
            return self._drain()
        self.target = max(self.target, trade_id)
        return ()

    @property
    def gap(self):
        if self.cursor is not None and self.target > self.cursor:
            return self.cursor + 1, self.target
        return None

    def offer(self, item):
        trade = item.trade
        if trade.symbol != self.symbol:
            raise ValueError("Trade belongs to another product")
        trade_id = trade.trade_id
        prior = self.pending.get(trade_id) or self.recent.get(trade_id)
        if prior is not None:
            if prior.trade != trade:
                raise ValueError(f"Conflicting copies of trade {trade_id}")
            return ()
        if self.cursor is not None and trade_id <= self.cursor:
            return ()
        if len(self.pending) >= self.capacity and trade_id != (self.cursor or 0) + 1:
            raise OverflowError("Trade recovery buffer is full")
        self.pending[trade_id] = item
        self.target = trade_id if self.target is None else max(self.target, trade_id)
        return self._drain()

    def _remember(self, item):
        self.recent[item.trade.trade_id] = item
        if len(self.recent) > self.capacity:
            self.recent.popitem(last=False)

    def _drain(self):
        if self.cursor is None:
            return ()
        ready = []
        while self.cursor + 1 in self.pending:
            self.cursor += 1
            item = self.pending.pop(self.cursor)
            self._remember(item)
            ready.append(item)
        return tuple(ready)

    def abandon(self, through):
        """Skip missing IDs explicitly while preserving every buffered trade."""
        if self.cursor is None:
            self.cursor = min(self.pending, default=through) - 1
        kept = []
        for key in sorted(self.pending):
            if key > through:
                break
            item = self.pending.pop(key)
            self._remember(item)
            kept.append(item)
        self.cursor = max(self.cursor, through)
        self.target = max(self.target or through, through)
        return (*kept, *self._drain())
