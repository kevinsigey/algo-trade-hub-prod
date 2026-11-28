"""POST /api/portfolio/orders: the signed-in-only hand order endpoint.

The properties that matter: no admin session, no order (401, and submit is never called);
the order goes through paper_orders.submit -- the codebase's only order path -- with a
client_order_id that carries the idea tag when an idea is named; and each refusal from the
order path maps to an honest status (switch off 409, duplicate 409, account 424, refused 422).
"""
import pytest
from fastapi.testclient import TestClient

from tradehub.api import admin, machine_api, main
from tradehub.api.dependencies import get_supabase
from tradehub.portfolio import paper_orders


@pytest.fixture
def api(monkeypatch):
    sent = []

    def fake_submit(symbol, qty, side, client_order_id, **kwargs):
        sent.append({"symbol": symbol, "qty": qty, "side": side,
                     "client_order_id": client_order_id, **kwargs})
        return {"id": "alpaca-1", "status": "accepted"}

    monkeypatch.setattr(paper_orders, "submit", fake_submit)
    # The held-share cap reads the account; the default fixture account holds plenty.
    monkeypatch.setattr(machine_api, "stop_capacity", lambda symbol, side, book=None: 10_000)
    main.app.dependency_overrides[get_supabase] = lambda: object()
    main.app.dependency_overrides[admin.require_admin] = lambda: {"email": "kevin@example.com"}
    yield TestClient(main.app), sent
    main.app.dependency_overrides.clear()


def test_an_order_needs_admin(api):
    client, sent = api
    main.app.dependency_overrides.pop(admin.require_admin)
    r = client.post("/api/portfolio/orders", json={"symbol": "XLE", "qty": 1, "side": "buy"})
    assert r.status_code == 401
    assert sent == []


def test_a_market_order_goes_through_submit_with_a_manual_tag(api):
    client, sent = api
    r = client.post("/api/portfolio/orders", json={"symbol": "xle", "qty": 3, "side": "buy"})
    assert r.status_code == 200
    body = r.json()
    assert body["placed_by"] == "kevin@example.com"
    assert body["client_order_id"].startswith("manual-")
    assert sent == [{"symbol": "XLE", "qty": 3, "side": "buy", "client_order_id": body["client_order_id"],
                     "order_type": "market", "time_in_force": "day", "limit_price": None,
                     "stop_price": None, "trail_percent": None, "trail_price": None, "book": "main"}]


def test_an_idea_order_carries_the_idea_tag(api):
    client, sent = api
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "XLE", "qty": 1, "side": "buy", "idea_id": 12})
    assert r.status_code == 200
    assert r.json()["client_order_id"].startswith("idea-12-manual-")
    assert not r.json()["client_order_id"].startswith("idea-12-stop-")  # never a protective tag


def test_a_limit_order_needs_a_price_and_passes_it(api):
    client, sent = api
    bad = client.post("/api/portfolio/orders",
                      json={"symbol": "XLE", "qty": 1, "side": "buy", "order_type": "limit"})
    assert bad.status_code == 422 and sent == []
    ok = client.post("/api/portfolio/orders",
                     json={"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "limit",
                           "limit_price": 91.5, "time_in_force": "cls"})
    assert ok.status_code == 200
    assert sent[0]["limit_price"] == 91.5 and sent[0]["time_in_force"] == "cls"


def test_protective_shapes_are_refused(api):
    client, sent = api
    for payload in ({"symbol": "XLE", "qty": 1, "side": "buy", "order_type": "stop", "limit_price": 1},
                    {"symbol": "XLE", "qty": 1, "side": "buy", "time_in_force": "gtc"},
                    {"symbol": "not a ticker!", "qty": 1, "side": "buy"},
                    {"symbol": "XLE", "qty": 1, "side": "hold"}):
        assert client.post("/api/portfolio/orders", json=payload).status_code == 422, payload
    assert sent == []


# ── native stops (issue #623, 2026-11-27) ────────────────────────────────────

def test_a_stop_places_with_a_rest_tag_and_its_stop_price(api):
    client, sent = api
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "TTWO", "qty": 200, "side": "sell", "order_type": "stop",
                          "stop_price": 207.0, "time_in_force": "gtc"})
    assert r.status_code == 200
    assert r.json()["client_order_id"].startswith("manual-rest-")
    assert sent[0]["order_type"] == "stop" and sent[0]["stop_price"] == 207.0
    assert sent[0]["time_in_force"] == "gtc"


def test_a_stop_limit_places_with_both_prices(api):
    client, sent = api
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "XLE", "qty": 5, "side": "sell", "order_type": "stop_limit",
                          "stop_price": 65.0, "limit_price": 64.5, "time_in_force": "day"})
    assert r.status_code == 200
    assert sent[0]["stop_price"] == 65.0 and sent[0]["limit_price"] == 64.5


def test_a_trailing_stop_places_by_percent_or_by_price(api):
    client, sent = api
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "TTWO", "qty": 200, "side": "sell", "order_type": "trailing_stop",
                          "trail_percent": 5, "time_in_force": "gtc"})
    assert r.status_code == 200 and sent[0]["trail_percent"] == 5 and sent[0]["trail_price"] is None
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "TTWO", "qty": 200, "side": "sell", "order_type": "trailing_stop",
                          "trail_price": 3.25, "time_in_force": "day"})
    assert r.status_code == 200 and sent[1]["trail_price"] == 3.25 and sent[1]["trail_percent"] is None


def test_an_idea_tagged_stop_and_a_gtc_limit_ride_the_rest_family(api):
    client, sent = api
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "stop",
                          "stop_price": 80.0, "idea_id": 12})
    assert r.status_code == 200
    assert r.json()["client_order_id"].startswith("idea-12-manual-rest-")
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "XLE", "qty": 1, "side": "buy", "order_type": "limit",
                          "limit_price": 90.0, "time_in_force": "gtc"})
    assert r.status_code == 200
    assert r.json()["client_order_id"].startswith("manual-rest-")


def test_a_stop_larger_than_the_held_position_is_refused(api, monkeypatch):
    client, sent = api
    monkeypatch.setattr(machine_api, "stop_capacity", lambda symbol, side, book=None: 5)
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "XLE", "qty": 10, "side": "sell", "order_type": "stop",
                          "stop_price": 65.0, "time_in_force": "gtc"})
    assert r.status_code == 422 and "5 uncovered shares" in r.json()["detail"]
    assert sent == []
    # Within the held position the same stop places.
    ok = client.post("/api/portfolio/orders",
                     json={"symbol": "XLE", "qty": 5, "side": "sell", "order_type": "stop",
                           "stop_price": 65.0, "time_in_force": "gtc"})
    assert ok.status_code == 200 and len(sent) == 1


def test_a_stop_whose_position_cannot_be_read_is_refused_closed(api, monkeypatch):
    client, sent = api

    from tradehub.portfolio.alpaca_paper import AccountNotConnected

    def no_account(symbol, side, book=None):
        raise AccountNotConnected("no keys")

    monkeypatch.setattr(machine_api, "stop_capacity", no_account)
    r = client.post("/api/portfolio/orders",
                    json={"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "trailing_stop",
                          "trail_percent": 5, "time_in_force": "gtc"})
    assert r.status_code == 424
    assert sent == []


def test_stop_shape_refusals(api):
    client, sent = api
    for payload in (
            {"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "trailing_stop"},  # neither trail field
            {"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "trailing_stop",
             "trail_percent": 5, "trail_price": 3.0},  # both trail fields
            {"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "trailing_stop", "trail_percent": 150},
            {"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "stop_limit", "stop_price": 65.0},  # no limit
            {"symbol": "XLE", "qty": 1, "side": "sell", "order_type": "stop", "stop_price": 65.0,
             "time_in_force": "opg"},  # stops cannot ride the open
            {"symbol": "XLE", "qty": 1, "side": "buy", "order_type": "market", "time_in_force": "gtc"},
            {"symbol": "XLE", "qty": 1, "side": "buy", "order_type": "market",
             "stop_price": 65.0},  # protective fields refuse on a market order, never silently drop
            {"symbol": "XLE", "qty": 1, "side": "buy", "order_type": "limit", "limit_price": 90.0,
             "trail_percent": 5},  # ... and on a limit order
            {"symbol": "SPY261113P00570000", "qty": 1, "side": "sell", "order_type": "stop",
             "stop_price": 5.0}):  # stops are shares-only
        assert client.post("/api/portfolio/orders", json=payload).status_code == 422, payload
    assert sent == []


def test_order_path_refusals_map_to_honest_statuses(api, monkeypatch):
    client, _ = api

    def raise_disabled(*a, **k):
        raise paper_orders.OrdersDisabled("TRADEHUB_PAPER_ORDERS is off")

    monkeypatch.setattr(paper_orders, "submit", raise_disabled)
    r = client.post("/api/portfolio/orders", json={"symbol": "XLE", "qty": 1, "side": "buy"})
    assert r.status_code == 409 and "off" in r.json()["detail"]

    def raise_rejected(*a, **k):
        raise paper_orders.OrderRejected("insufficient buying power")

    monkeypatch.setattr(paper_orders, "submit", raise_rejected)
    r = client.post("/api/portfolio/orders", json={"symbol": "XLE", "qty": 1, "side": "buy"})
    assert r.status_code == 422 and "buying power" in r.json()["detail"]


@pytest.fixture
def cancel_api(monkeypatch):
    cancelled = []

    def fake_cancel_any(order_id, **kwargs):
        cancelled.append({"order_id": order_id, **kwargs})

    monkeypatch.setattr(paper_orders, "cancel_any", fake_cancel_any)
    main.app.dependency_overrides[get_supabase] = lambda: object()
    main.app.dependency_overrides[admin.require_admin] = lambda: {"email": "kevin@example.com"}
    yield TestClient(main.app), cancelled
    main.app.dependency_overrides.clear()


def test_a_cancel_needs_admin(cancel_api):
    client, cancelled = cancel_api
    main.app.dependency_overrides.pop(admin.require_admin)
    r = client.delete("/api/portfolio/orders/alpaca-1")
    assert r.status_code == 401
    assert cancelled == []


def test_a_cancel_goes_through_cancel_any_on_the_named_book(cancel_api):
    client, cancelled = cancel_api
    r = client.delete("/api/portfolio/orders/alpaca-1?book=big")
    assert r.status_code == 200
    assert r.json()["cancelled"] == "alpaca-1" and r.json()["book"] == "big"
    assert r.json()["cancelled_by"] == "kevin@example.com"
    assert cancelled == [{"order_id": "alpaca-1", "book": "big"}]
    r = client.delete("/api/portfolio/orders/alpaca-2")
    assert r.status_code == 200 and cancelled[-1] == {"order_id": "alpaca-2", "book": "main"}


def test_a_cancel_refusals_map_to_honest_statuses(cancel_api, monkeypatch):
    client, _ = cancel_api

    def raise_gone(*a, **k):
        raise paper_orders.OrderGone("alpaca-1")

    monkeypatch.setattr(paper_orders, "cancel_any", raise_gone)
    r = client.delete("/api/portfolio/orders/alpaca-1")
    assert r.status_code == 409 and "already" in r.json()["detail"]

    def raise_disabled(*a, **k):
        raise paper_orders.OrdersDisabled("the book's order switch is off")

    monkeypatch.setattr(paper_orders, "cancel_any", raise_disabled)
    r = client.delete("/api/portfolio/orders/alpaca-1")
    assert r.status_code == 409 and "off" in r.json()["detail"]

    def raise_value(*a, **k):
        raise ValueError("not an order id")

    monkeypatch.setattr(paper_orders, "cancel_any", raise_value)
    r = client.delete("/api/portfolio/orders/alpaca-1")
    assert r.status_code == 422

    r = client.delete("/api/portfolio/orders/alpaca-1?book=nope")
    assert r.status_code == 400
