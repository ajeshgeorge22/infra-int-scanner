"""Shop app: storefront, catalog, cart, orders and payments, with Redis as the store. Shoppers buy things."""

from __future__ import annotations

import json
import os
import random
import time
import urllib.request
import uuid
from typing import Any

import redis
from common import (
    SERVICE,
    UPSTREAM_ERRORS,
    UPSTREAM_LATENCY,
    Counter,
    Reply,
    as_json,
    call,
    generate_load,
    log,
    serve,
)

URLS = {name: f"http://{name}:8080" for name in ("storefront", "catalog", "cart", "orders", "payments")}
PRODUCTS = [
    {"id": i, "name": f"Product {i}", "price": 5 + i * 37 % 90, "tags": [f"tag-{i % 7}", f"tag-{i % 11}"]}
    for i in range(400)
]
store = redis.Redis(host=os.environ.get("REDIS_HOST", "redis"), socket_timeout=2, socket_connect_timeout=2)

if SERVICE == "orders":
    ORDERS = Counter("shop_orders_total", "Orders by result", ["result"])


def stored(action: Any) -> Any:
    """Use Redis, measured like every other dependency."""
    started = time.perf_counter()
    try:
        return action()
    except redis.RedisError as exc:
        UPSTREAM_ERRORS.labels("redis").inc()
        log("error", f"Request to redis failed: {type(exc).__name__}", upstream="redis")
        raise
    finally:
        UPSTREAM_LATENCY.labels("redis").observe(time.perf_counter() - started)


def catalog(path: str, query: dict[str, str], _: Any) -> Reply | None:
    if path != "/products":
        return None
    word = query.get("q", "")
    found = sorted((p for p in PRODUCTS if word in p["name"] or word in p["tags"]), key=lambda p: p["price"])
    return as_json(200, found[:50])


def cart(path: str, query: dict[str, str], body: Any) -> Reply | None:
    key = f"cart:{query.get('user', '')[:40]}"
    if path == "/add" and body:
        product = PRODUCTS[int(body["product"]) % len(PRODUCTS)]
        stored(lambda: store.pipeline().hincrby(key, product["id"], 1).expire(key, 600).execute())
        return as_json(200, {"added": product["id"]})
    if path == "/items":
        items = stored(lambda: store.hgetall(key))
        return as_json(200, {k.decode(): int(v) for k, v in items.items()})
    if path == "/clear":
        stored(lambda: store.delete(key))
        return as_json(200, {})
    return None


def payments(path: str, _: dict[str, str], body: Any) -> Reply | None:
    if path != "/pay" or not body:
        return None
    time.sleep(random.uniform(0.03, 0.09))  # noqa: S311  The bank answers in its own time.
    if random.random() < 0.02:  # noqa: S311
        return as_json(402, {"error": "declined"})
    return as_json(200, {"payment": uuid.uuid4().hex, "amount": body["amount"]})


def orders(path: str, query: dict[str, str], _: Any) -> Reply | None:
    if path != "/checkout":
        return None
    user = urllib.request.quote(query.get("user", "")[:40])
    status, raw = call("cart", f"{URLS['cart']}/items?user={user}")
    if status != 200:
        return as_json(502, {"error": "The cart is not available."})
    items = json.loads(raw)
    if not items:
        return as_json(409, {"error": "The cart is empty."})
    amount = sum(PRODUCTS[int(i)]["price"] * n for i, n in items.items())
    status, raw = call("payments", f"{URLS['payments']}/pay", {"amount": amount})
    if status != 200:
        ORDERS.labels("declined" if status == 402 else "failed").inc()
        return as_json(status, {"error": "The payment did not go through."})
    order = uuid.uuid4().hex
    stored(lambda: store.setex(f"order:{order}", 900, json.dumps({"items": items, "amount": amount})))
    call("cart", f"{URLS['cart']}/clear?user={user}")
    ORDERS.labels("paid").inc()
    return as_json(200, {"order": order, "amount": amount})


def storefront(path: str, query: dict[str, str], _: Any) -> Reply | None:
    user = urllib.request.quote(query.get("user", "")[:40])
    if path == "/":
        status, raw = call("catalog", f"{URLS['catalog']}/products?q=tag-{random.randrange(7)}")  # noqa: S311
        return (200, raw, "application/json") if status == 200 else as_json(502, {"error": "No catalog."})
    if path == "/add":
        body = {"product": random.randrange(len(PRODUCTS))}  # noqa: S311
        status, raw = call("cart", f"{URLS['cart']}/add?user={user}", body)
    elif path == "/checkout":
        status, raw = call("orders", f"{URLS['orders']}/checkout?user={user}", timeout=8)
    else:
        return None
    return status, raw or b"{}", "application/json"


def shopper() -> None:
    user = uuid.uuid4().hex

    def visit(path: str) -> None:
        urllib.request.urlopen(f"{URLS['storefront']}{path}?user={user}", timeout=10).close()  # noqa: S310

    visit("/")
    for _ in range(random.randint(1, 3)):  # noqa: S311
        visit("/add")
        time.sleep(random.uniform(0.1, 0.5))  # noqa: S311
    if random.random() < 0.6:  # noqa: S311
        visit("/checkout")


if SERVICE == "shoppers":
    generate_load(shopper, rate=3, heavy_rate=30, most_pending=80)
    serve()
else:
    serve(
        {"storefront": storefront, "catalog": catalog, "cart": cart, "orders": orders, "payments": payments}[
            SERVICE
        ]
    )
