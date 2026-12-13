from decimal import Decimal

import pytest

from orderbook.book import OrderBook

D = Decimal


@pytest.fixture
def book():
    book = OrderBook()
    book.load_snapshot([(D("99"), D("3")), (D("100"), D("2"))],
                       [(D("102"), D("4")), (D("101"), D("1"))])
    return book


def test_snapshot_sorts_bids_descending_and_asks_ascending(book):
    metrics = book.metrics(2, 2)

    assert [(row.price, row.quantity) for row in metrics.bids] == [(100, 2), (99, 3)]
    assert [(row.price, row.quantity) for row in metrics.asks] == [(101, 1), (102, 4)]


def test_batch_replaces_adds_and_removes_levels_in_order(book):
    book.apply_changes(iter([
        ("bid", D("100"), D("0.25")),
        ("ask", D("101"), D("0")),
        ("bid", D("100.50"), D("1.75")),
        ("ask", D("200"), D("0")),
        ("bid", D("100"), D("0.5")),
    ]))

    metrics = book.metrics(3, 3)
    assert [(row.price, row.quantity) for row in metrics.bids] == [
        (D("100.50"), D("1.75")), (100, D("0.5")), (99, 3),
    ]
    assert [(row.price, row.quantity) for row in metrics.asks] == [(102, 4)]


def test_snapshot_replaces_both_sides(book):
    book.load_snapshot([(D("103"), D("1"))], [])
    metrics = book.metrics(10, 10)

    assert metrics.best_bid == 103
    assert len(metrics.bids) == 1
    assert not metrics.asks


def test_spread_mid_price_basis_points_and_cumulative_depth(book):
    metrics = book.metrics(2, 2)

    assert metrics.best_bid == 100
    assert metrics.best_ask == 101
    assert metrics.spread == 1
    assert metrics.mid_price == D("100.5")
    assert metrics.spread_bps == D(1) / D("100.5") * 10_000
    assert [row.cumulative for row in metrics.bids] == [2, 5]
    assert [row.cumulative for row in metrics.asks] == [1, 5]
    assert metrics.bid_liquidity == metrics.ask_liquidity == 5


def test_display_and_imbalance_can_use_different_number_of_levels(book):
    one_level = book.metrics(2, 1)
    two_levels = book.metrics(1, 2)

    assert len(one_level.bids) == 2
    assert one_level.imbalance == D(1) / 3
    assert len(two_levels.bids) == 1
    assert two_levels.imbalance == 0
    assert two_levels.bid_liquidity == 2
    assert two_levels.ask_liquidity == 1


@pytest.mark.parametrize(
    "bids, asks, expected",
    [([], [], None), ([(D(100), D(1))], [], D(1)), ([], [(D(101), D(1))], D(-1))],
)
def test_empty_and_one_sided_books(bids, asks, expected):
    book = OrderBook()
    book.load_snapshot(bids, asks)
    metrics = book.metrics(5, 5)

    assert metrics.spread is None
    assert metrics.mid_price is None
    assert metrics.spread_bps is None
    assert metrics.imbalance == expected


@pytest.mark.parametrize(
    "invalid",
    [("bid", D("NaN"), D(1)), ("ask", D(0), D(1)), ("ask", D(101), D(-1)),
     ("other", D(101), D(1))],
)
def test_invalid_batch_leaves_existing_book_intact(book, invalid):
    before = book.metrics(2, 2)
    with pytest.raises(ValueError):
        book.apply_changes([("bid", D(100), D(0)), invalid])

    assert book.metrics(2, 2) == before


def test_invalid_snapshot_does_not_replace_either_side(book):
    before = book.metrics(2, 2)
    with pytest.raises(ValueError, match="Duplicate snapshot price"):
        book.load_snapshot([(D(97), D(1))], [(D(101), D(2)), (D(101), D(3))])

    assert book.metrics(2, 2) == before
