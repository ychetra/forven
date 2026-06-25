"""Binance USD-M Futures testnet exchange connector.

Implements the same public interface as forven/exchange/hyperliquid.py so all
existing callers work without modification.  Activated by setting:

    FORVEN_EXCHANGE=binance_futures

in .env.  Testnet (testnet.binancefuture.com) is on by default via
FORVEN_BINANCE_TESTNET=true.  Free credentials at testnet.binancefuture.com —
no deposit required.
"""

import logging
import os
import time

import ccxt

log = logging.getLogger("forven.exchange.binance_futures")

_exchange_instance: ccxt.binanceusdm | None = None


_TESTNET_BASE = "https://testnet.binancefuture.com"

# CCXT's set_sandbox_mode(True) for binanceusdm is deprecated.
# We override the fapi URLs directly to point at the testnet host.
_TESTNET_URLS = {
    "fapiPublic":    f"{_TESTNET_BASE}/fapi/v1",
    "fapiPublicV2":  f"{_TESTNET_BASE}/fapi/v2",
    "fapiPublicV3":  f"{_TESTNET_BASE}/fapi/v3",
    "fapiPrivate":   f"{_TESTNET_BASE}/fapi/v1",
    "fapiPrivateV2": f"{_TESTNET_BASE}/fapi/v2",
    "fapiPrivateV3": f"{_TESTNET_BASE}/fapi/v3",
    "fapiData":      f"{_TESTNET_BASE}/futures/data",
}


def _get_exchange() -> ccxt.binanceusdm:
    global _exchange_instance
    if _exchange_instance is None:
        api_key = os.environ.get("FORVEN_BINANCE_API_KEY", "")
        api_secret = os.environ.get("FORVEN_BINANCE_API_SECRET", "")
        testnet = os.environ.get("FORVEN_BINANCE_TESTNET", "true").lower() in ("1", "true", "yes")

        cfg: dict = {
            "apiKey": api_key,
            "secret": api_secret,
            "options": {
                "defaultType": "future",
                # Disable spot-currency fetch that hits api.binance.com/sapi —
                # the testnet doesn't expose that endpoint.
                "fetchCurrencies": False,
                "warnOnFetchCurrencies": False,
            },
        }
        if testnet:
            cfg["urls"] = {"api": _TESTNET_URLS}

        _exchange_instance = ccxt.binanceusdm(cfg)
    return _exchange_instance


def _reset_exchange() -> None:
    """Force re-creation of the exchange client (e.g. after env var change)."""
    global _exchange_instance
    _exchange_instance = None


def _symbol(asset: str) -> str:
    """Convert bare coin name (BTC) to CCXT USD-M perpetual symbol (BTC/USDT:USDT)."""
    coin = asset.upper().strip()
    if "/" in coin:
        return coin
    return f"{coin}/USDT:USDT"


def _coin(symbol: str) -> str:
    """Extract bare coin from CCXT symbol (BTC/USDT:USDT → BTC)."""
    return symbol.split("/")[0].upper()


def _make_order_response(
    order: dict,
    mid: float,
    size: float,
    stop_order_id: str | None = None,
    tp_order_id: str | None = None,
    stop_loss: float | None = None,
    take_profit: float | None = None,
) -> dict:
    """Build a response dict matching the shape hyperliquid.py returns."""
    fill_price = float(order.get("average") or order.get("price") or mid)
    filled_sz = float(order.get("filled") or order.get("amount") or size)
    order_id = str(order.get("id", ""))

    order_ids: dict[str, str] = {"entry": order_id}
    if stop_order_id:
        order_ids["stop"] = stop_order_id
    if tp_order_id:
        order_ids["take_profit"] = tp_order_id

    return {
        "status": "ok",
        "response": {
            "type": "order",
            "data": {
                "statuses": [
                    {"filled": {"totalSz": str(filled_sz), "avgPx": str(fill_price)}}
                ]
            },
        },
        "mid": mid,
        "entry_price": fill_price,
        "order_id": order_id,
        "entry_order_id": order_id,
        "stop_order_id": stop_order_id,
        "take_profit_order_id": tp_order_id,
        "order_ids": order_ids,
        "stop_loss": stop_loss,
        "take_profit": take_profit,
        "requested_size": size,
        "filled_size": filled_sz,
    }


def _place_stop_market(ex: ccxt.binanceusdm, sym: str, side: str, size: float, stop_price: float) -> str | None:
    """Place a STOP_MARKET reduce-only order; return order id or None on failure."""
    try:
        o = ex.create_order(
            sym, "STOP_MARKET", side, float(size),
            params={"stopPrice": float(stop_price), "reduceOnly": True, "closePosition": False},
        )
        return str(o.get("id", ""))
    except Exception as exc:
        log.warning("STOP_MARKET placement failed (%s @ %s): %s", sym, stop_price, exc)
        return None


def _place_take_profit_market(ex: ccxt.binanceusdm, sym: str, side: str, size: float, tp_price: float) -> str | None:
    """Place a TAKE_PROFIT_MARKET reduce-only order; return order id or None on failure."""
    try:
        o = ex.create_order(
            sym, "TAKE_PROFIT_MARKET", side, float(size),
            params={"stopPrice": float(tp_price), "reduceOnly": True, "closePosition": False},
        )
        return str(o.get("id", ""))
    except Exception as exc:
        log.warning("TAKE_PROFIT_MARKET placement failed (%s @ %s): %s", sym, tp_price, exc)
        return None


# ---------------------------------------------------------------------------
# Public API (mirrors forven/exchange/hyperliquid.py)
# ---------------------------------------------------------------------------

def resolve_configured_testnet(default_testnet: bool | None = None) -> bool:
    return os.environ.get("FORVEN_BINANCE_TESTNET", "true").lower() in ("1", "true", "yes")


def get_all_mids(testnet: bool = True) -> dict[str, float]:
    """Return {COIN: last_price} for all USDT-settled perpetuals on Binance Futures."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        from forven.sim.mock_exchange import sim_get_all_mids
        return sim_get_all_mids()

    try:
        ex = _get_exchange()
        tickers = ex.fetch_tickers()
        prices: dict[str, float] = {}
        for sym, ticker in tickers.items():
            if ":USDT" not in sym:
                continue
            mid = ticker.get("last") or ticker.get("close")
            if mid:
                try:
                    p = float(mid)
                    if p > 0:
                        prices[_coin(sym)] = p
                except (TypeError, ValueError):
                    pass
        return prices
    except Exception as exc:
        log.warning("get_all_mids failed: %s", exc)
        return {}


def market_order(
    asset: str,
    side: str,
    size: float,
    stop_loss_price: float | None = None,
    take_profit_price: float | None = None,
    idempotency_key: str | None = None,
    testnet: bool = True,
    vault_address: str | None = None,
) -> dict:
    """Place a market order on Binance Futures testnet."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        from forven.sim.mock_exchange import sim_market_order
        return sim_market_order(asset, side, size, stop_loss_price, take_profit_price)

    ex = _get_exchange()
    sym = _symbol(asset)
    is_buy = side.upper() in ("B", "BUY", "LONG")
    ccxt_side = "buy" if is_buy else "sell"

    mids = get_all_mids(testnet)
    mid = float(mids.get(asset.upper(), 0) or 0)
    if mid == 0:
        return {"error": f"Could not get mid price for {asset}"}

    if stop_loss_price is not None:
        if (is_buy and stop_loss_price >= mid) or ((not is_buy) and stop_loss_price <= mid):
            return {
                "error": (
                    f"refusing inverted stop-loss for {asset}: sl={stop_loss_price} is not on "
                    f"the loss side of entry ~{mid} (is_buy={is_buy})"
                )
            }

    try:
        order = ex.create_order(sym, "market", ccxt_side, float(size))
    except Exception as exc:
        return {"error": str(exc)}

    sl_side = "sell" if is_buy else "buy"
    stop_order_id = None
    tp_order_id = None

    if stop_loss_price:
        stop_order_id = _place_stop_market(ex, sym, sl_side, size, stop_loss_price)
    if take_profit_price:
        tp_order_id = _place_take_profit_market(ex, sym, sl_side, size, take_profit_price)

    return _make_order_response(order, mid, size, stop_order_id, tp_order_id, stop_loss_price, take_profit_price)


def limit_order(
    asset: str,
    side: str,
    size: float,
    price: float,
    stop_loss_price: float | None = None,
    take_profit_price: float | None = None,
    tif: str = "Gtc",
    idempotency_key: str | None = None,
    testnet: bool = True,
    vault_address: str | None = None,
) -> dict:
    """Place a limit order on Binance Futures testnet."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        from forven.sim.mock_exchange import sim_market_order
        return sim_market_order(asset, side, size, stop_loss_price, take_profit_price)

    ex = _get_exchange()
    sym = _symbol(asset)
    is_buy = side.upper() in ("B", "BUY", "LONG")
    ccxt_side = "buy" if is_buy else "sell"

    tif_map = {"Gtc": "GTC", "Ioc": "IOC", "Alo": "GTX", "Fok": "FOK"}
    bn_tif = tif_map.get(tif, "GTC")

    mids = get_all_mids(testnet)
    mid = float(mids.get(asset.upper(), 0) or 0)
    if mid == 0:
        return {"error": f"Could not get mid price for {asset}"}

    if stop_loss_price is not None:
        if (is_buy and stop_loss_price >= mid) or ((not is_buy) and stop_loss_price <= mid):
            return {
                "error": (
                    f"refusing inverted stop-loss for {asset}: sl={stop_loss_price} is not on "
                    f"the loss side of entry ~{mid} (is_buy={is_buy})"
                )
            }

    try:
        order = ex.create_order(
            sym, "limit", ccxt_side, float(size), float(price),
            params={"timeInForce": bn_tif},
        )
    except Exception as exc:
        return {"error": str(exc)}

    sl_side = "sell" if is_buy else "buy"
    stop_order_id = None
    tp_order_id = None

    if stop_loss_price:
        stop_order_id = _place_stop_market(ex, sym, sl_side, size, stop_loss_price)
    if take_profit_price:
        tp_order_id = _place_take_profit_market(ex, sym, sl_side, size, take_profit_price)

    return _make_order_response(order, mid, size, stop_order_id, tp_order_id, stop_loss_price, take_profit_price)


def cancel_order(asset: str, oid: int, testnet: bool = True, vault_address: str | None = None) -> dict:
    """Cancel an order by ID."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        return {"status": "ok", "cancelled": True, "oid": oid}

    ex = _get_exchange()
    sym = _symbol(asset)
    try:
        result = ex.cancel_order(str(oid), sym)
        return {"status": "ok", "result": result}
    except Exception as exc:
        return {"error": str(exc)}


def cancel_all_orders(asset: str | None = None, testnet: bool = True, vault_address: str | None = None) -> list[dict]:
    """Cancel all open orders, optionally for a specific asset."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        return []

    ex = _get_exchange()
    try:
        if asset:
            sym = _symbol(asset)
            results = ex.cancel_all_orders(sym)
            return [{"status": "ok", "result": results}]

        open_orders = ex.fetch_open_orders()
        cancelled = []
        for o in open_orders:
            try:
                ex.cancel_order(o["id"], o["symbol"])
                cancelled.append({"status": "ok", "id": o["id"]})
            except Exception as e:
                cancelled.append({"error": str(e), "id": o["id"]})
        return cancelled
    except Exception as exc:
        return [{"error": str(exc)}]


def close_position(
    asset: str,
    size: float,
    side: str = "sell",
    testnet: bool = True,
    vault_address: str | None = None,
    *,
    slippage_bps: float | None = None,
) -> dict:
    """Close a position with a reduce-only market order."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        from forven.sim.mock_exchange import sim_close_position
        return sim_close_position(asset, size, side)

    ex = _get_exchange()
    sym = _symbol(asset)
    is_buy = side.lower() in ("b", "buy")
    ccxt_side = "buy" if is_buy else "sell"

    mids = get_all_mids(testnet)
    mid = float(mids.get(asset.upper(), 0) or 0)
    if mid == 0:
        return {"error": f"Could not get mid price for {asset}"}

    try:
        order = ex.create_order(sym, "market", ccxt_side, float(size), params={"reduceOnly": True})
    except Exception as exc:
        return {"error": str(exc)}

    fill_price = float(order.get("average") or order.get("price") or mid)
    order_id = str(order.get("id", ""))
    filled_sz = float(order.get("filled") or size)

    return {
        "status": "ok",
        "response": {
            "type": "order",
            "data": {
                "statuses": [
                    {"filled": {"totalSz": str(filled_sz), "avgPx": str(fill_price)}}
                ]
            },
        },
        "mid": mid,
        "close_price": fill_price,
        "exit_price": fill_price,
        "order_id": order_id,
        "requested_size": float(size),
        "filled_size": filled_sz,
        "slippage_bps": slippage_bps if slippage_bps is not None else 300.0,
    }


def get_positions(testnet: bool = True, *, account_address: str | None = None) -> dict:
    """Return open positions in the same shape as the HL connector."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        from forven.sim.mock_exchange import sim_get_positions
        return sim_get_positions()

    ex = _get_exchange()
    try:
        # Use direct fapi endpoint to avoid load_markets() hitting spot sapi
        acct = ex.fapiPrivateV2GetAccount()
        raw_positions = acct.get("positions", [])
    except Exception as exc:
        log.warning("get_positions failed: %s", exc)
        return {"positions": [], "marginSummary": {}}

    positions = []
    for pos in raw_positions:
        try:
            # fapiPrivateV2GetAccount positions use positionAmt (signed: + long, - short)
            amt = float(pos.get("positionAmt") or 0)
        except (TypeError, ValueError):
            amt = 0.0
        if amt == 0:
            continue
        sym = pos.get("symbol", "")
        coin = sym.replace("USDT", "").replace("BUSD", "") if sym else ""
        entry_px = float(pos.get("entryPrice") or 0)
        leverage = float(pos.get("leverage") or 1)
        positions.append({
            "position": {
                "coin": coin,
                "szi": str(amt),  # signed: positive=long, negative=short
                "entryPx": str(entry_px),
                "leverage": {"type": "isolated", "value": int(max(1, round(leverage)))},
            }
        })

    return {
        "positions": positions,
        "marginSummary": get_account_value(testnet),
    }


def get_account_value(
    testnet: bool = True,
    require_connection: bool = False,
    *,
    account_address: str | None = None,
) -> dict:
    """Return account equity and balance."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        from forven.sim.mock_exchange import sim_get_account_value
        return sim_get_account_value()

    try:
        ex = _get_exchange()
        # Use the direct futures account endpoint — fetch_balance() triggers
        # load_markets() which calls the spot sapi endpoint unavailable on testnet.
        acct = ex.fapiPrivateV2GetAccount()
    except Exception as exc:
        if require_connection:
            raise
        log.debug("get_account_value: exchange unavailable (%s)", exc)
        return {
            "accountValue": 10_000.0,
            "totalMarginUsed": 0.0,
            "totalNtlPos": 0.0,
            "totalRawUsd": 10_000.0,
            "source": "paper",
        }

    total = float(acct.get("totalWalletBalance") or 0)
    margin = float(acct.get("totalInitialMargin") or 0)
    ntl = float(acct.get("totalPositionInitialMargin") or 0)
    free = float(acct.get("availableBalance") or 0)

    return {
        "accountValue": total,
        "totalMarginUsed": margin,
        "totalNtlPos": ntl,
        "totalRawUsd": total,
        "withdrawable": free,
        "source": "exchange",
    }


def get_open_orders(testnet: bool = True, *, account_address: str | None = None) -> list:
    """Return open orders in a normalised shape."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        return []

    ex = _get_exchange()
    try:
        orders = ex.fetch_open_orders()
        return [
            {
                "coin": _coin(o.get("symbol", "")),
                "oid": o.get("id"),
                "side": "B" if o.get("side") == "buy" else "A",
                "limitPx": str(o.get("price") or ""),
                "sz": str(o.get("remaining") or o.get("amount") or ""),
                "timestamp": o.get("timestamp", 0),
                "orderType": o.get("type", ""),
            }
            for o in orders
        ]
    except Exception as exc:
        log.warning("get_open_orders failed: %s", exc)
        return []


def get_user_fills(
    testnet: bool = True,
    *,
    account_address: str | None = None,
    start_time_ms: int | None = None,
) -> list[dict]:
    """Return recent fills normalised to approximate the HL fill shape."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        return []

    ex = _get_exchange()
    try:
        trades = ex.fetch_my_trades(since=start_time_ms)
        return [
            {
                "coin": _coin(t.get("symbol", "")),
                "px": str(t.get("price") or ""),
                "sz": str(t.get("amount") or ""),
                "side": "B" if t.get("side") == "buy" else "A",
                "time": t.get("timestamp", 0),
                "dir": "Open Long" if t.get("side") == "buy" else "Open Short",
                "closedPnl": str(t.get("info", {}).get("realizedPnl") or "0"),
                "fee": str(t.get("fee", {}).get("cost") or "0"),
                "oid": t.get("order"),
                "hash": t.get("id"),
            }
            for t in trades
        ]
    except Exception as exc:
        log.debug("get_user_fills failed: %s", exc)
        return []


def set_leverage(
    asset: str,
    leverage: float,
    *,
    testnet: bool = True,
    vault_address: str | None = None,
    is_cross: bool | None = None,
) -> dict:
    """Set per-asset leverage on Binance Futures."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        return {"status": "ok", "sim": True}

    ex = _get_exchange()
    sym = _symbol(asset)
    try:
        lev = max(1, int(round(float(leverage or 1))))
        result = ex.set_leverage(lev, sym)
        return {"status": "ok", "result": result}
    except Exception as exc:
        return {"error": str(exc)}


def place_protective_stop(
    asset: str,
    position_direction: str,
    size: float,
    stop_loss_price: float,
    *,
    testnet: bool = True,
    vault_address: str | None = None,
) -> dict:
    """Place a reduce-only STOP_MARKET for an existing position."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        return {
            "status": "ok",
            "stop_loss": float(stop_loss_price),
            "stop_order_id": f"sim-stop-{int(time.time() * 1000)}",
            "source": "sim",
        }

    ex = _get_exchange()
    sym = _symbol(asset)
    direction = str(position_direction or "").strip().lower()
    is_long = direction != "short"
    sl_side = "sell" if is_long else "buy"

    stop_order_id = _place_stop_market(ex, sym, sl_side, abs(float(size)), float(stop_loss_price))
    if stop_order_id is None:
        return {"error": f"STOP_MARKET placement failed for {asset} @ {stop_loss_price}"}
    return {
        "status": "ok",
        "stop_loss": float(stop_loss_price),
        "stop_order_id": stop_order_id,
        "order_id": stop_order_id,
        "order_ids": {"stop": stop_order_id},
    }


def place_take_profit(
    asset: str,
    position_direction: str,
    size: float,
    take_profit_price: float,
    *,
    testnet: bool = True,
    vault_address: str | None = None,
) -> dict:
    """Place a reduce-only TAKE_PROFIT_MARKET for an existing position."""
    from forven.sim.clock import is_sim_active
    if is_sim_active():
        return {
            "status": "ok",
            "take_profit": float(take_profit_price),
            "take_profit_order_id": f"sim-tp-{int(time.time() * 1000)}",
            "source": "sim",
        }

    ex = _get_exchange()
    sym = _symbol(asset)
    direction = str(position_direction or "").strip().lower()
    is_long = direction != "short"
    tp_side = "sell" if is_long else "buy"

    tp_order_id = _place_take_profit_market(ex, sym, tp_side, abs(float(size)), float(take_profit_price))
    if tp_order_id is None:
        return {"error": f"TAKE_PROFIT_MARKET placement failed for {asset} @ {take_profit_price}"}
    return {
        "status": "ok",
        "take_profit": float(take_profit_price),
        "take_profit_order_id": tp_order_id,
        "order_id": tp_order_id,
        "order_ids": {"take_profit": tp_order_id},
    }


def get_candles(coin: str, interval: str = "1h", bars: int = 220, testnet: bool = True) -> list[float]:
    """Return a list of closing prices for the given coin/interval."""
    ex = _get_exchange()
    sym = _symbol(coin)
    try:
        ohlcv = ex.fetch_ohlcv(sym, interval, limit=bars)
        return [float(c[4]) for c in ohlcv]
    except Exception as exc:
        log.warning("get_candles failed for %s: %s", coin, exc)
        return []
