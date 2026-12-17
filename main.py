#!/usr/bin/env python3
# Revision: rebalance cadence re-checked before submission.
"""Solana hourly bars: 12h momentum, top 3, 48h trend filter.

Records hourly closes, ranks symbols by 12-bar return, and
holds only the top 3 whose 48-bar trend is also positive,
equally weighted within the caps. Rebalances every 8 bars:
sell dropouts first, buy replacements on the next bar (sell
proceeds cannot fund a same-reply buy). Holds cash when
nothing qualifies. Deterministic: no clock, no randomness.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars  # noqa: E402

# Strategy parameters: 12h momentum confirmed by 48h trend.
LOOKBACK = 12
TREND = 48
REBALANCE_EVERY = 8
TOP_N = 3
SLIPPAGE_BPS = 300
history = {}
targets = []
buy_pending = False


def volatility(closes):
    """Mean absolute hourly move over the lookback window.

    Short-horizon momentum is noisy, so the ranking discounts
    jumpy series: score is momentum minus half the volatility,
    favouring steady climbs over single-bar spikes.
    """
    window = closes[-LOOKBACK:]
    if len(window) < 2:
        return 0.0
    moves = []
    for prev, cur in zip(window, window[1:]):
        if prev > 0:
            moves.append(abs(cur / prev - 1.0))
    if not moves:
        return 0.0
    return sum(moves) / len(moves)


def steady_enough(closes):
    """Reject series whose latest bar alone moved over 15%.

    A gap that large on an hourly bar usually marks a thin
    pool; with an 8-bar rebalance the bot would be buying the
    top of a print that rarely repeats in the forward window.
    """
    if len(closes) < 2 or closes[-2] <= 0:
        return False
    return abs(closes[-1] / closes[-2] - 1.0) <= 0.15


def ranked_symbols():
    scored = []
    for symbol, closes in history.items():
        if len(closes) <= TREND:
            continue
        if closes[-1 - LOOKBACK] <= 0 or closes[-1 - TREND] <= 0:
            continue
        if not steady_enough(closes):
            continue
        change = closes[-1] / closes[-1 - LOOKBACK] - 1.0
        trend = closes[-1] / closes[-1 - TREND] - 1.0
        if change <= 0 or trend <= 0:
            continue
        score = change + trend / 3 - volatility(closes) / 2
        if score > 0:
            scored.append((score, symbol))
    scored.sort(reverse=True)
    return [symbol for _score, symbol in scored[:TOP_N]]


def buy_orders(state, max_orders):
    orders = []
    if targets and state.cash > 0:
        share = state.cash // len(targets)
        for symbol in targets:
            if len(orders) >= max_orders:
                break
            amount = min(share, state.weight_room(symbol))
            if amount > 0:
                orders.append({"side": "buy", "symbol": symbol,
                               "notional_quote_units": amount,
                               "max_slippage_bps": SLIPPAGE_BPS})
    return orders


def on_batch(state, batch):
    global targets, buy_pending
    for bar in batch["bars"]:
        history.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    max_orders = state.hello["caps"]["max_orders_per_bar"]
    if buy_pending:
        buy_pending = False
        return buy_orders(state, max_orders)
    tradable = state.seq - state.warmup_bars
    if tradable % REBALANCE_EVERY != 0:
        return []
    targets = ranked_symbols()
    orders = []
    for symbol, holding in sorted(state.positions.items()):
        if symbol not in targets and holding.qty > 0 and len(orders) < max_orders:
            orders.append({"side": "sell", "symbol": symbol,
                           "qty": holding.qty,
                           "max_slippage_bps": SLIPPAGE_BPS})
    if orders:
        buy_pending = True
        return orders
    return buy_orders(state, max_orders)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
