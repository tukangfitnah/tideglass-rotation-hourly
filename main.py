"""Tideglass rotation: cold-start hourly momentum with a chop filter.

Protocol agent-fun/bars-replay/v1: read a hello line, then one batch
per hourly bar, answer each batch with one reply echoing its seq.
Orders fill at the next bar's open.  The final window is 72 bars with
no warmup, so every signal renormalises over the history that exists
so far instead of waiting for a fixed lookback to fill.

The book seats three or four leaders near the 25 percent weight cap,
reviewed every fourth live bar.  A name's score blends 2/6/14/30-bar
momentum, discounts it by recent jitter and by how choppy the path
was (net move over gross move), and adds a small boost for a washed
out name printing a strong reclaim bar.  Breadth across the basket
sets gross exposure: broad strength runs near full, a broad slide
keeps only a probe.  Trailing and hard stops bench a name for a few
bars, a tiered drawdown brake protects the 25 percent guardrail, and
a pacer forces small real trades late in the window so the eight
trade floor is met even in a flat tape.  Deterministic, standard
library only, no clock, no network, no randomness.
"""

import json
import sys

# Intent: only names whose blended score clears zero take a fresh
# slot, so a falling tape parks in cash and beats buy-and-hold by
# absence, while breadth scaling keeps the upside tail when leaders
# actually run.  Reviews every fourth bar keep fee churn down.
CAP_BPS = 2380            # per-name aim, buffer under the 2500 cap
REVIEW_EVERY = 4
FIRST_LIVE = 3            # first seating once 3 live bars are known
SWAP_EDGE = 0.03         # score lead a challenger needs over a holder
FLOOR_SCORE = 0.0      # weakest score that may take a fresh slot
RECLAIM_BOOST = 0.03
TRAIL_DROP = 0.045        # exit 4.5% under the best close since entry
TRAIL_ARM = 0.02          # trailing stop arms after a 2% gain
HARD_DROP = 0.065         # exit 6.5% under cost
BENCH_BARS = 4
DD_SOFT = 0.09            # halve aims past 9% portfolio drawdown
DD_HARD = 0.16            # flatten and rest past 16%
DD_REST = 6
IMPACT_BPS = 55           # cap one order's modelled pool impact
SLIP_BPS = 320
MIN_NOTIONAL = 1_000_000  # 1 USDC in quote units
DRIFT_BAND = 0.04        # ignore target drift under 4% of equity


class Tideglass:
    def __init__(self, hello):
        self.spec = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.warmup = int(hello.get("warmup_bars") or 0)
        self.closes = {name: [] for name in self.spec}
        self.ranges = {name: [] for name in self.spec}
        self.depth = {}
        self.best_close = {}
        self.bench_until = {}
        self.aims = {}
        self.peak_equity = int(hello["capital"]["quote_units"])
        self.rest_until = -1
        self.brake_armed = True
        self.fills = 0
        self.sent = 0
        self.live = 0
        self.serial = 0
        self.pending_exit = set()

    def price(self, symbol, raw):
        return int(raw) / 10 ** self.spec[symbol]["price_scale"]

    def move(self, symbol, bars):
        hist = self.closes[symbol]
        if len(hist) <= bars or hist[-1 - bars] <= 0:
            return None
        return hist[-1] / hist[-1 - bars] - 1.0

    def jitter(self, symbol):
        hist = self.closes[symbol][-13:]
        steps = [abs(hist[i] / hist[i - 1] - 1.0)
                 for i in range(1, len(hist)) if hist[i - 1] > 0]
        return sum(steps) / len(steps) if steps else 0.0

    def efficiency(self, symbol):
        hist = self.closes[symbol][-9:]
        if len(hist) < 4:
            return 0.5
        gross = sum(abs(hist[i] - hist[i - 1]) for i in range(1, len(hist)))
        if gross <= 0:
            return 0.5
        return abs(hist[-1] - hist[0]) / gross

    def rsi(self, symbol):
        hist = self.closes[symbol][-15:]
        if len(hist) < 3:
            return 50.0
        up = down = 0.0
        for prev, cur in zip(hist, hist[1:]):
            diff = cur - prev
            if diff > 0:
                up += diff
            else:
                down -= diff
        if down == 0:
            return 100.0
        return 100.0 - 100.0 / (1.0 + up / down)

    def score(self, symbol):
        parts = []
        for bars, weight in ((2, 0.30), (6, 0.30), (14, 0.25), (30, 0.15)):
            got = self.move(symbol, bars)
            if got is not None:
                parts.append((got, weight))
        if not parts:
            got = self.move(symbol, 1)
            return got if got is not None else -9.0
        total = sum(w for _, w in parts)
        blended = sum(m * w for m, w in parts) / total
        value = blended - 0.45 * self.jitter(symbol)
        value *= 0.65 + 0.35 * self.efficiency(symbol)
        if self.rsi(symbol) > 84.0:
            value -= 0.02
        return value

    def reclaiming(self, symbol):
        hist = self.closes[symbol]
        if len(hist) < 10:
            return False
        peak = max(hist[-24:])
        if peak <= 0 or hist[-1] / peak - 1.0 > -0.09:
            return False
        if hist[-1] <= hist[-2] or self.rsi(symbol) >= 38.0:
            return False
        low, high = self.ranges[symbol][-1]
        if high <= low:
            return False
        return (hist[-1] - low) / (high - low) > 0.62

    def regime(self):
        moves = sorted(m for m in (self.move(s, 12) for s in self.spec)
                       if m is not None)
        if not moves:
            return 3, 1.0
        median = moves[len(moves) // 2]
        breadth = sum(1 for m in moves if m > 0)
        if median >= 0.01 and breadth >= 4:
            return 4, 0.98
        if median >= -0.01:
            return 3, 1.0
        if median >= -0.035:
            return 3, 0.62
        return 2, 0.38

    def reseat(self, seq, held):
        slots, scale = self.regime()
        ladder = []
        for symbol in self.spec:
            if len(self.closes[symbol]) < 3:
                continue
            if seq <= self.bench_until.get(symbol, -1):
                continue
            value = self.score(symbol)
            if self.reclaiming(symbol):
                value += RECLAIM_BOOST
            ladder.append((value, symbol))
        ladder.sort(reverse=True)
        scores = {symbol: value for value, symbol in ladder}
        holders = [s for s in held if s in scores]
        weakest_holder = min((scores[s] for s in holders), default=None)
        seated = []
        for value, symbol in ladder:
            if len(seated) >= slots:
                break
            if value <= FLOOR_SCORE and symbol not in holders:
                continue
            if (symbol not in holders and weakest_holder is not None
                    and len(holders) >= slots
                    and value <= weakest_holder + SWAP_EDGE
                    and sum(1 for c in seated if c in holders) < len(holders)):
                continue
            seated.append(symbol)
        for value, symbol in ladder:
            if len(seated) >= slots:
                break
            if symbol not in seated and value > FLOOR_SCORE:
                seated.append(symbol)
        self.aims = {s: int(CAP_BPS * scale) for s in seated[:slots]}

    def order(self, side, symbol, amount):
        self.serial += 1
        self.sent += 1
        field = "notional_quote_units" if side == "buy" else "qty"
        return {"side": side, "client_id": f"t{self.serial}",
                "symbol": symbol, field: str(int(amount)),
                "max_slippage_bps": SLIP_BPS}

    def impact_capped(self, symbol, amount):
        legs = self.depth.get(symbol) or []
        inverse = 0.0
        for leg in legs:
            leg_usdc = int(leg) / 1_000_000.0
            if leg_usdc > 0:
                inverse += 1.0 / leg_usdc
        if inverse <= 0:
            return amount
        cap_usdc = (IMPACT_BPS / 10_000.0) / inverse
        return min(amount, int(cap_usdc * 10 ** self.quote_scale))

    def mark(self, symbol, pos):
        hist = self.closes[symbol]
        if not hist:
            return 0
        meta = self.spec[symbol]
        raw_close = int(round(hist[-1] * 10 ** meta["price_scale"]))
        return (int(pos["qty"]) * raw_close * 10 ** self.quote_scale
                // 10 ** (meta["qty_scale"] + meta["price_scale"]))

    def decide(self, batch):
        seq = batch["seq"]
        account = batch.get("account") or {}
        cash = int(account.get("cash_quote_units", 0))
        equity = int(account.get("equity_quote_units", 0))
        held = {p["symbol"]: p for p in account.get("positions") or []}
        for fill in batch.get("fills") or []:
            if fill.get("status") == "filled":
                self.fills += 1
        # A stop anchor is dropped only once the position is really
        # gone; a rejected exit keeps its anchor and retries.
        for symbol in list(self.best_close):
            if symbol not in held:
                self.best_close.pop(symbol, None)
                self.pending_exit.discard(symbol)
        if seq < self.warmup or equity <= 0:
            return []
        self.live += 1
        self.peak_equity = max(self.peak_equity, equity)
        dd = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0

        marks = {}
        for symbol, pos in held.items():
            hist = self.closes[symbol]
            if hist:
                prev = self.best_close.get(symbol, hist[-1])
                self.best_close[symbol] = max(prev, hist[-1])
            marks[symbol] = self.mark(symbol, pos)

        if dd >= DD_HARD and self.brake_armed:
            self.rest_until = seq + DD_REST
            self.brake_armed = False
        resting = seq <= self.rest_until
        if not resting and not self.brake_armed and not held:
            self.peak_equity = int(equity / 0.88)
            self.brake_armed = True
            dd = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0

        if resting or self.live < FIRST_LIVE:
            aim_now = {}
        else:
            if (self.live - FIRST_LIVE) % REVIEW_EVERY == 0 or not self.aims:
                self.reseat(seq, set(held))
            aim_now = dict(self.aims)
            if dd >= DD_SOFT:
                aim_now = {s: bps // 2 for s, bps in aim_now.items()}

        orders = []
        exiting = set()
        for symbol, pos in held.items():
            hist = self.closes[symbol]
            cost = int(pos.get("cost_quote_units", 0))
            value = marks.get(symbol, 0)
            tripped = False
            best = self.best_close.get(symbol)
            entry_px = (cost / 10 ** self.quote_scale) / (int(pos["qty"]) / 10 ** self.spec[symbol]["qty_scale"]) if cost > 0 and int(pos["qty"]) > 0 else 0.0
            if (hist and best and entry_px > 0
                    and best > entry_px * (1.0 + TRAIL_ARM)
                    and hist[-1] < best * (1.0 - TRAIL_DROP)):
                tripped = True
            if cost > 0 and value < cost * (1.0 - HARD_DROP):
                tripped = True
            if tripped:
                self.bench_until[symbol] = seq + BENCH_BARS
                self.pending_exit.add(symbol)
            if tripped or symbol not in aim_now or symbol in self.pending_exit:
                if int(pos["qty"]) > 0:
                    orders.append(self.order("sell", symbol, int(pos["qty"])))
                exiting.add(symbol)
            else:
                aim_value = equity * aim_now[symbol] // 10_000
                overage = value - aim_value
                past_cap = value > equity * 0.25
                if (overage > 0 and value > 0
                        and (past_cap or overage > equity * 0.02)):
                    qty = int(pos["qty"]) * overage // value
                    if qty > 0:
                        orders.append(self.order("sell", symbol, qty))
                        exiting.add(symbol)

        spendable = int(cash * 0.995)

        # Trade-floor pacer: from live bar 40, if fills plus orders in
        # flight cannot reach eight with room to spare, force one small
        # real trade per bar.  A held name is trimmed, otherwise the
        # deepest name gets a small clip; either way it is a fill the
        # guardrail counts, not a review that may emit nothing.
        pace = self.fills
        if (pace < 10 and self.live >= 40 and self.live <= 68
                and not resting and len(orders) < 16):
            need = 10 - pace
            bars_left = 69 - self.live
            if need >= bars_left - 6 or self.live % 2 == 0:
                candidates = [s for s in held if s not in exiting]
                if candidates:
                    weakest = min(candidates, key=lambda s: self.score(s))
                    qty = max(1, int(held[weakest]["qty"]) // 4)
                    orders.append(self.order("sell", weakest, qty))
                    exiting.add(weakest)
                else:
                    pool = [s for s in self.spec if s not in exiting]
                    best = max(pool, key=lambda s: self.score(s)) if pool else None
                    amount = self.impact_capped(best, int(equity * 0.04)) if best else 0
                    if (best and spendable > amount and amount >= MIN_NOTIONAL
                            and marks.get(best, 0) + amount <= equity * 0.24):
                        orders.append(self.order("buy", best, amount))
                        spendable -= amount
                        marks[best] = marks.get(best, 0) + amount

        for symbol, bps in aim_now.items():
            if symbol in exiting or spendable <= 0 or len(orders) >= 16:
                continue
            if seq <= self.bench_until.get(symbol, -1):
                continue
            if symbol in self.pending_exit:
                continue
            shortfall = equity * bps // 10_000 - marks.get(symbol, 0)
            if shortfall <= equity * DRIFT_BAND:
                continue
            amount = self.impact_capped(symbol, min(shortfall, spendable))
            if amount < MIN_NOTIONAL:
                continue
            orders.append(self.order("buy", symbol, amount))
            spendable -= amount
        return orders[:16]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Tideglass(msg)
        elif kind == "batch" and bot is not None:
            for bar in msg["bars"]:
                symbol = bar["symbol"]
                if symbol in bot.spec:
                    bot.closes[symbol].append(bot.price(symbol, bar["c"]))
                    bot.ranges[symbol].append(
                        (bot.price(symbol, bar["l"]),
                         bot.price(symbol, bar["h"])))
                    bot.depth[symbol] = bar.get("c_depth") or []
            reply = {"type": "reply", "seq": msg["seq"],
                     "orders": bot.decide(msg)}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
