#!/usr/bin/env python3
# Revision: rewritten with a cleaner ranking pass.
"""Hourly Solana bars, afternoon edition.

Idea in one breath: follow strength that has lasted. A symbol
only earns a place when its last twelve hours gained ground
and its last forty-eight agree, and even then the bot prefers
the calm climbers over the jumpy ones. Three names at most,
equal weight, reviewed every eight bars. Cash is a position
too: when nothing qualifies, the bot simply sits out.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "vendor"))
import makefun_bars  # noqa: E402

FAST = 12          # hours of momentum that must be positive
SLOW = 48          # hours of trend that must agree
REVIEW = 8         # bars between portfolio reviews
MAX_NAMES = 3      # concentrated, but never a single bet
SLIP = 300         # basis points of slippage we will tolerate
JUMP_LIMIT = 0.15  # one bar moving more than this smells thin

closes_by_symbol = {}
wanted = []
owes_buys = False


def hourly_moves(series):
    """Fractional move of each recent bar, oldest first."""
    tail = series[-FAST:]
    return [b / a - 1.0 for a, b in zip(tail, tail[1:]) if a > 0]


def calmness_penalty(series):
    """Average absolute hourly move; jumpier series score less."""
    moves = hourly_moves(series)
    if not moves:
        return 0.0
    return sum(abs(m) for m in moves) / len(moves)


def last_bar_was_sane(series):
    """True unless the newest bar leapt by more than the limit."""
    if len(series) < 2 or series[-2] <= 0:
        return False
    return abs(series[-1] / series[-2] - 1.0) <= JUMP_LIMIT


def score_symbol(series):
    """Momentum plus a third of trend, minus half the jumpiness.

    Returns None for anything that fails a gate: not enough
    history, a non-positive fast or slow window, or a wild
    final bar. Only genuinely rising, reasonably calm series
    come back with a number attached.
    """
    if len(series) <= SLOW:
        return None
    anchor_fast = series[-1 - FAST]
    anchor_slow = series[-1 - SLOW]
    if anchor_fast <= 0 or anchor_slow <= 0:
        return None
    if not last_bar_was_sane(series):
        return None
    fast_gain = series[-1] / anchor_fast - 1.0
    slow_gain = series[-1] / anchor_slow - 1.0
    if fast_gain <= 0 or slow_gain <= 0:
        return None
    score = fast_gain + slow_gain / 3.0 - calmness_penalty(series) / 2.0
    return score if score > 0 else None


def pick_winners():
    """The best MAX_NAMES symbols right now, strongest first."""
    ranked = []
    for symbol, series in closes_by_symbol.items():
        score = score_symbol(series)
        if score is not None:
            ranked.append((score, symbol))
    ranked.sort(reverse=True)
    return [symbol for _score, symbol in ranked[:MAX_NAMES]]


def spend_cash(state, budget):
    """Split free cash evenly across the wanted names."""
    if not wanted or state.cash <= 0:
        return []
    each = state.cash // len(wanted)
    orders = []
    for symbol in wanted:
        if len(orders) >= budget:
            break
        room = state.weight_room(symbol)
        amount = each if each < room else room
        if amount > 0:
            orders.append({
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": SLIP,
            })
    return orders


def on_batch(state, batch):
    """Record bars; on review bars, rotate toward the winners.

    Sells go out first and buys wait for the next bar, because
    sale proceeds cannot fund a purchase in the same reply.
    """
    global wanted, owes_buys
    for bar in batch["bars"]:
        closes_by_symbol.setdefault(bar["symbol"], []).append(int(bar["c"]))
    if state.warming_up:
        return []
    budget = state.hello["caps"]["max_orders_per_bar"]
    if owes_buys:
        owes_buys = False
        return spend_cash(state, budget)
    if (state.seq - state.warmup_bars) % REVIEW != 0:
        return []
    wanted = pick_winners()
    sells = []
    for symbol in sorted(state.positions):
        holding = state.positions[symbol]
        if symbol not in wanted and holding.qty > 0:
            if len(sells) < budget:
                sells.append({
                    "side": "sell",
                    "symbol": symbol,
                    "qty": holding.qty,
                    "max_slippage_bps": SLIP,
                })
    if sells:
        owes_buys = True
        return sells
    return spend_cash(state, budget)


if __name__ == "__main__":
    makefun_bars.run(on_batch)
