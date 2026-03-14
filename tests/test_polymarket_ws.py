"""Tests for PolymarketWSClient orderbook caching.

Tests cache logic, best bid/ask/mid computation, depth calculation,
and ticker-to-market mapping. Does NOT test actual WebSocket connections.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from p500.data.polymarket_ws import PolymarketWSClient


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

CONDITION_A = "0xabc123"
CONDITION_B = "0xdef456"


def _make_orderbook(
    bids: list[tuple[str, str]],
    asks: list[tuple[str, str]],
) -> dict:
    """Build an orderbook cache entry from (price, size) tuples."""
    return {
        "bids": [{"price": p, "size": s} for p, s in bids],
        "asks": [{"price": p, "size": s} for p, s in asks],
    }


# ---------------------------------------------------------------------------
# Best bid
# ---------------------------------------------------------------------------


class TestGetBestBid:
    """get_best_bid returns the highest bid price."""

    def test_single_bid(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [{"price": "0.55", "size": "100.0"}],
            "asks": [],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_best_bid(CONDITION_A) == pytest.approx(0.55)

    def test_multiple_bids_returns_highest(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [
                {"price": "0.50", "size": "200.0"},
                {"price": "0.55", "size": "100.0"},
                {"price": "0.45", "size": "300.0"},
            ],
            "asks": [],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_best_bid(CONDITION_A) == pytest.approx(0.55)

    def test_empty_bids_returns_none(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [],
            "asks": [],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_best_bid(CONDITION_A) is None

    def test_unknown_market_returns_none(self) -> None:
        client = PolymarketWSClient()
        assert client.get_best_bid("unknown") is None


# ---------------------------------------------------------------------------
# Best ask
# ---------------------------------------------------------------------------


class TestGetBestAsk:
    """get_best_ask returns the lowest ask price."""

    def test_single_ask(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [],
            "asks": [{"price": "0.60", "size": "50.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_best_ask(CONDITION_A) == pytest.approx(0.60)

    def test_multiple_asks_returns_lowest(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [],
            "asks": [
                {"price": "0.65", "size": "100.0"},
                {"price": "0.60", "size": "200.0"},
                {"price": "0.70", "size": "50.0"},
            ],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_best_ask(CONDITION_A) == pytest.approx(0.60)

    def test_empty_asks_returns_none(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [],
            "asks": [],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_best_ask(CONDITION_A) is None

    def test_unknown_market_returns_none(self) -> None:
        client = PolymarketWSClient()
        assert client.get_best_ask("unknown") is None


# ---------------------------------------------------------------------------
# Mid price
# ---------------------------------------------------------------------------


class TestGetMidPrice:
    """get_mid_price returns (best_bid + best_ask) / 2."""

    def test_mid_price_calculation(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [{"price": "0.50", "size": "100.0"}],
            "asks": [{"price": "0.60", "size": "100.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_mid_price(CONDITION_A) == pytest.approx(0.55)

    def test_tight_spread(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [{"price": "0.54", "size": "100.0"}],
            "asks": [{"price": "0.56", "size": "100.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_mid_price(CONDITION_A) == pytest.approx(0.55)

    def test_no_bids_returns_none(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [],
            "asks": [{"price": "0.60", "size": "100.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_mid_price(CONDITION_A) is None

    def test_no_asks_returns_none(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [{"price": "0.50", "size": "100.0"}],
            "asks": [],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_mid_price(CONDITION_A) is None

    def test_unknown_market_returns_none(self) -> None:
        client = PolymarketWSClient()
        assert client.get_mid_price("unknown") is None


# ---------------------------------------------------------------------------
# Depth calculation
# ---------------------------------------------------------------------------


class TestGetDepth:
    """get_depth returns total USD within N cents of mid price."""

    def test_depth_within_default_3_cents(self) -> None:
        """Total size of orders within 3 cents of mid (0.55)."""
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [
                {"price": "0.54", "size": "100.0"},  # within 3c of 0.55
                {"price": "0.53", "size": "200.0"},  # within 3c of 0.55
                {"price": "0.50", "size": "500.0"},  # outside 3c
            ],
            "asks": [
                {"price": "0.56", "size": "150.0"},  # within 3c of 0.55
                {"price": "0.57", "size": "250.0"},  # within 3c of 0.55
                {"price": "0.60", "size": "400.0"},  # outside 3c
            ],
            "last_update": datetime.now(tz=timezone.utc),
        }
        depth = client.get_depth(CONDITION_A, within_cents=3)
        # 100 + 200 + 150 + 250 = 700
        assert depth is not None
        assert depth == pytest.approx(700.0)

    def test_depth_custom_range(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [
                {"price": "0.54", "size": "100.0"},  # 1c from 0.55
                {"price": "0.53", "size": "200.0"},  # 2c from 0.55
            ],
            "asks": [
                {"price": "0.56", "size": "150.0"},  # 1c from 0.55
            ],
            "last_update": datetime.now(tz=timezone.utc),
        }
        depth = client.get_depth(CONDITION_A, within_cents=1)
        # Only 0.54 (1c away) and 0.56 (1c away) qualify
        assert depth is not None
        assert depth == pytest.approx(250.0)

    def test_depth_no_mid_returns_none(self) -> None:
        client = PolymarketWSClient()
        client._orderbooks[CONDITION_A] = {
            "bids": [],
            "asks": [],
            "last_update": datetime.now(tz=timezone.utc),
        }
        assert client.get_depth(CONDITION_A) is None

    def test_depth_unknown_market_returns_none(self) -> None:
        client = PolymarketWSClient()
        assert client.get_depth("unknown") is None


# ---------------------------------------------------------------------------
# Ticker-to-market mapping
# ---------------------------------------------------------------------------


class TestTickerMapping:
    """set_market_mapping / get_price_for_ticker convenience layer."""

    def test_set_and_get_price(self) -> None:
        client = PolymarketWSClient()
        client.set_market_mapping("AAPL", "closes_above_200", CONDITION_A)
        client._orderbooks[CONDITION_A] = {
            "bids": [{"price": "0.50", "size": "100.0"}],
            "asks": [{"price": "0.60", "size": "100.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }
        price = client.get_price_for_ticker("AAPL", "closes_above_200")
        assert price == pytest.approx(0.55)

    def test_unmapped_ticker_returns_none(self) -> None:
        client = PolymarketWSClient()
        assert client.get_price_for_ticker("AAPL", "closes_above_200") is None

    def test_mapped_but_no_orderbook_returns_none(self) -> None:
        client = PolymarketWSClient()
        client.set_market_mapping("AAPL", "closes_above_200", CONDITION_A)
        assert client.get_price_for_ticker("AAPL", "closes_above_200") is None

    def test_multiple_mappings(self) -> None:
        client = PolymarketWSClient()
        client.set_market_mapping("AAPL", "closes_above_200", CONDITION_A)
        client.set_market_mapping("TSLA", "closes_below_150", CONDITION_B)

        client._orderbooks[CONDITION_A] = {
            "bids": [{"price": "0.70", "size": "100.0"}],
            "asks": [{"price": "0.80", "size": "100.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }
        client._orderbooks[CONDITION_B] = {
            "bids": [{"price": "0.30", "size": "100.0"}],
            "asks": [{"price": "0.40", "size": "100.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }

        assert client.get_price_for_ticker("AAPL", "closes_above_200") == pytest.approx(0.75)
        assert client.get_price_for_ticker("TSLA", "closes_below_150") == pytest.approx(0.35)

    def test_overwrite_mapping(self) -> None:
        """Setting the same ticker+contract again overwrites."""
        client = PolymarketWSClient()
        client.set_market_mapping("AAPL", "closes_above_200", CONDITION_A)
        client.set_market_mapping("AAPL", "closes_above_200", CONDITION_B)

        client._orderbooks[CONDITION_B] = {
            "bids": [{"price": "0.40", "size": "100.0"}],
            "asks": [{"price": "0.50", "size": "100.0"}],
            "last_update": datetime.now(tz=timezone.utc),
        }

        price = client.get_price_for_ticker("AAPL", "closes_above_200")
        assert price == pytest.approx(0.45)


# ---------------------------------------------------------------------------
# Last update time
# ---------------------------------------------------------------------------


class TestLastUpdateTime:
    """last_update_time tracks when data was last received."""

    def test_no_data_returns_none(self) -> None:
        client = PolymarketWSClient()
        assert client.last_update_time is None

    def test_after_orderbook_update(self) -> None:
        client = PolymarketWSClient()
        now = datetime.now(tz=timezone.utc)
        client._orderbooks[CONDITION_A] = {
            "bids": [{"price": "0.50", "size": "100.0"}],
            "asks": [{"price": "0.60", "size": "100.0"}],
            "last_update": now,
        }
        client._last_update = now
        assert client.last_update_time == now


# ---------------------------------------------------------------------------
# Message processing
# ---------------------------------------------------------------------------


class TestProcessMessage:
    """_process_book_message parses orderbook updates correctly."""

    def test_book_update_populates_cache(self) -> None:
        client = PolymarketWSClient()
        message = {
            "event_type": "book",
            "market": CONDITION_A,
            "bids": [
                {"price": "0.50", "size": "100.0"},
                {"price": "0.55", "size": "200.0"},
            ],
            "asks": [
                {"price": "0.60", "size": "150.0"},
                {"price": "0.65", "size": "50.0"},
            ],
        }
        client._process_book_message(message)

        assert client.get_best_bid(CONDITION_A) == pytest.approx(0.55)
        assert client.get_best_ask(CONDITION_A) == pytest.approx(0.60)

    def test_book_update_replaces_previous(self) -> None:
        """Each book message replaces the full orderbook, not appends."""
        client = PolymarketWSClient()

        msg1 = {
            "event_type": "book",
            "market": CONDITION_A,
            "bids": [{"price": "0.50", "size": "100.0"}],
            "asks": [{"price": "0.60", "size": "100.0"}],
        }
        client._process_book_message(msg1)
        assert client.get_best_bid(CONDITION_A) == pytest.approx(0.50)

        msg2 = {
            "event_type": "book",
            "market": CONDITION_A,
            "bids": [{"price": "0.70", "size": "100.0"}],
            "asks": [{"price": "0.80", "size": "100.0"}],
        }
        client._process_book_message(msg2)
        assert client.get_best_bid(CONDITION_A) == pytest.approx(0.70)
        assert client.get_best_ask(CONDITION_A) == pytest.approx(0.80)

    def test_book_update_sets_last_update(self) -> None:
        client = PolymarketWSClient()
        message = {
            "event_type": "book",
            "market": CONDITION_A,
            "bids": [{"price": "0.50", "size": "100.0"}],
            "asks": [{"price": "0.60", "size": "100.0"}],
        }
        client._process_book_message(message)
        assert client.last_update_time is not None

    def test_empty_book_message(self) -> None:
        """A book message with empty bids/asks creates an empty orderbook."""
        client = PolymarketWSClient()
        message = {
            "event_type": "book",
            "market": CONDITION_A,
            "bids": [],
            "asks": [],
        }
        client._process_book_message(message)
        assert client.get_best_bid(CONDITION_A) is None
        assert client.get_best_ask(CONDITION_A) is None


# ---------------------------------------------------------------------------
# Connection state
# ---------------------------------------------------------------------------


class TestConnectionState:
    """is_connected reflects connection status."""

    def test_initially_disconnected(self) -> None:
        client = PolymarketWSClient()
        assert client.is_connected() is False


# ---------------------------------------------------------------------------
# Subscribe message format
# ---------------------------------------------------------------------------


class TestSubscribeMessageFormat:
    """_build_subscribe_message creates correct JSON structure."""

    def test_subscribe_message(self) -> None:
        client = PolymarketWSClient()
        msg = client._build_subscribe_message(CONDITION_A)
        assert msg == {
            "type": "subscribe",
            "channel": "market",
            "markets": [CONDITION_A],
        }
