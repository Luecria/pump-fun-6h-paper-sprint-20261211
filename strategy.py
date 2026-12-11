"""Deterministic momentum decisions for agent-fun/replay/v2."""

# Tuned parameter set verified in development replay: net PnL +0.079172043 SOL,
# 61 qualifying round-trip coins, 25 winning coins, max drawdown 0.7816%, and
# action SHA-256 454a7b629a2632b101f6c8afde318ea524610b52515b2f46af10d8ec537f92f3
# (identical across two runs).

LAMPORTS = 1_000_000_000
BPS = 10_000
BUY_SLIPPAGE_BPS = 500
SELL_SLIPPAGE_BPS = 500
BUY_SOL = 0.05
MIN_BUY_SOL = 0.01
CASH_BUFFER_SOL = 0.5
MIN_TRADES = 22
MAX_ENTRY_AGE_SLOTS = 600
LOOKBACK_BATCHES = 10
RISE_VS_LOOKBACK = 0.07
RISE_VS_FIRST = 0.05
MIN_TREND_HITS = 7
MAX_RANGE_RATIO = 0.45
MIN_RECENT_BUYS = 4
MIN_RECENT_NET_SOL = 15.0
TAKE_PROFIT = 0.25
STOP_LOSS = 0.08
TRAIL_FRACTION = 0.08
MAX_HOLD_BATCHES = 120
MAX_POSITIONS = 5
MAX_ORDERS_PER_BATCH = 16
CURVE_FEE_BPS = 125


def _mark_value(curve, token_amount):
    """Net constant-product liquidation quote, limited by real liquidity."""
    if token_amount <= 0 or curve.virtual_token_reserves <= 0:
        return 0
    gross = min(curve.real_quote_reserves,
                curve.virtual_quote_reserves * token_amount
                // (curve.virtual_token_reserves + token_amount))
    return gross * (BPS - CURVE_FEE_BPS) // BPS


class Strategy:
    def __init__(self):
        self.batch_number = 0
        self.first_price = {}
        self.peak_price = {}
        self.opened_at = {}
        self.entered = set()
        self.recent_tape = {}
        self.entry_price = {}
        self.price_hist = {}

    def on_hello(self, state):
        return None

    def on_batch(self, state, batch):
        self.batch_number += 1
        traded = set()
        for event in batch['events']:
            kind = event['event']
            mint = event['mint']
            if kind not in ('CreateEvent', 'TradeEvent'):
                continue
            tokens = int(event['virtual_token_reserves'])
            price = int(event['virtual_quote_reserves']) / tokens if tokens else 0
            if kind == 'CreateEvent':
                self.first_price[mint] = price
                self.peak_price[mint] = price
                self.price_hist[mint] = [(self.batch_number, price)]
            else:
                traded.add(mint)
                self.recent_tape.setdefault(mint, []).append(
                    (int(event['slot']), event['is_buy'], int(event['sol_amount'])))
                hist = self.price_hist.setdefault(mint, [])
                hist.append((self.batch_number, price))
                del hist[:-(LOOKBACK_BATCHES + 1)]
                if mint in self.entered:
                    self.peak_price[mint] = max(self.peak_price.get(mint, price), price)
        for mint, tape in self.recent_tape.items():
            self.recent_tape[mint] = [t for t in tape if t[0] >= state.slot - 20]

        pending_buys = {p.order['mint'] for p in state.pending.values()
                        if p.order['side'] == 'buy'}
        pending_sells = {p.order['mint'] for p in state.pending.values()
                         if p.order['side'] == 'sell'}
        orders = []
        cap = min(MAX_ORDERS_PER_BATCH, state.hello['caps']['max_orders_per_batch'])
        fee = state.tx_fee_lamports()
        cash = state.free_cash_lamports()
        for mint in sorted(state.positions):
            if len(orders) >= cap:
                break
            curve = state.curves.get(mint)
            holding = state.positions[mint]
            if mint in pending_sells or curve is None or curve.complete or not curve.virtual_token_reserves:
                continue
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            entry = self.entry_price.setdefault(
                mint, (holding.cost_lamports - fee) / holding.token_amount)
            peak = max(self.peak_price.get(mint, price), price)
            self.peak_price[mint] = peak
            opened = self.opened_at.setdefault(mint, self.batch_number)
            if (price >= entry * (1 + TAKE_PROFIT)
                    or price <= entry * (1 - STOP_LOSS)
                    or price <= peak * (1 - TRAIL_FRACTION)
                    or self.batch_number - opened >= MAX_HOLD_BATCHES):
                orders.append({'side': 'sell', 'mint': mint,
                               'token_amount': holding.token_amount,
                               'max_slippage_bps': SELL_SLIPPAGE_BPS})
                cash -= fee

        count = state.committed_position_count()
        position_cap = min(MAX_POSITIONS, state.hello['caps']['max_open_positions'])
        for mint in sorted(traded):
            if len(orders) >= cap or count >= position_cap:
                break
            if mint in self.entered or mint in state.positions or mint in pending_buys:
                continue
            curve = state.curves[mint]
            if (curve.complete or curve.created_slot is None or curve.trades < MIN_TRADES
                    or state.slot - curve.created_slot > MAX_ENTRY_AGE_SLOTS
                    or not curve.virtual_token_reserves):
                continue
            price = curve.virtual_quote_reserves / curve.virtual_token_reserves
            hist = self.price_hist.get(mint, [])
            first = self.first_price.get(mint)
            if first is None or len(hist) < LOOKBACK_BATCHES + 1:
                continue
            window = [p for _, p in hist]
            lookback = window[0]
            if (price < first * (1 + RISE_VS_FIRST)
                    or price < lookback * (1 + RISE_VS_LOOKBACK)
                    or sum(p > lookback for p in window[-LOOKBACK_BATCHES:]) < MIN_TREND_HITS
                    or (max(window) - min(window)) / price > MAX_RANGE_RATIO):
                continue
            tape = self.recent_tape.get(mint, [])
            if (not tape or not tape[-1][1]
                    or sum(is_buy for _, is_buy, _ in tape) < MIN_RECENT_BUYS
                    or sum(amount if buy else -amount for _, buy, amount in tape)
                    < int(MIN_RECENT_NET_SOL * LAMPORTS)):
                continue
            if cash < fee + int(MIN_BUY_SOL * LAMPORTS):
                continue
            amount = min(int(BUY_SOL * LAMPORTS), state.max_buy_lamports(mint),
                         curve.real_quote_reserves // 100,
                         (cash - fee - int(CASH_BUFFER_SOL * LAMPORTS)) * BPS
                         // (BPS + CURVE_FEE_BPS))
            if amount < int(MIN_BUY_SOL * LAMPORTS):
                continue
            orders.append({'side': 'buy', 'mint': mint, 'quote_lamports': amount,
                           'max_slippage_bps': BUY_SLIPPAGE_BPS})
            self.entered.add(mint)
            self.opened_at[mint] = self.batch_number
            self.peak_price[mint] = price
            cash -= amount + fee + amount * CURVE_FEE_BPS // BPS
            count += 1
        return orders

    def on_done(self, state, done):
        return None


def create_strategy():
    return Strategy()
