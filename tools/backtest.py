"""Development approximation of the replay harness, using only the standard library."""
import argparse
from collections import defaultdict
import gzip
import hashlib
from itertools import groupby
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'vendor')]
from makefun_bot import BotState, Holding
from strategy import BPS, CURVE_FEE_BPS, LAMPORTS, _mark_value, create_strategy

DEFAULT_EVENTS = Path('/home/hatch/workspace/makefun/kits/'
    'u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8-kit/'
    'u-bryanphan-pump-fun-6h-paper-bot-sprint-free-ac241ad8-kit/dataset/events')
TX_FEE = 105_000
CAPITAL = 10 * LAMPORTS


def load_events(directory):
    # Retain only fields the shim and strategy consume, rather than raw metadata.
    fields = ('event', 'mint', 'slot', 'chain_seq', 'virtual_token_reserves',
              'virtual_quote_reserves', 'real_token_reserves',
              'real_quote_reserves', 'is_buy', 'sol_amount')
    events = []
    paths = sorted(directory.glob('*.gz'))
    if not paths:
        raise ValueError(f'No gzipped event files in {directory}')
    for path in paths:
        with gzip.open(path, 'rt', encoding='utf-8') as stream:
            for line in stream:
                if not line.strip():
                    continue
                raw = json.loads(line)
                if raw.get('event') not in ('CreateEvent', 'TradeEvent', 'CompleteEvent'):
                    continue
                event = {key: raw[key] for key in fields if key in raw}
                for key in ('slot', 'chain_seq'):
                    event[key] = int(event.get(key, 0))
                events.append(event)
    events.sort(key=lambda event: (event['slot'], event['chain_seq']))
    return events


class Replay:
    def __init__(self):
        hello = {'type': 'hello', 'protocol': 'agent-fun/replay/v2',
                 'seed': '0', 'capital': {'lamports': str(CAPITAL)},
                 'caps': {'max_open_positions': 5,
                          'max_order_bps_of_real_reserve': 100,
                          'max_orders_per_batch': 16},
                 'fees': {'base_fee_lamports': '5000',
                          'priority_fee_lamports': '100000'}}
        self.state = BotState(hello)
        self.strategy = create_strategy()
        self.strategy.on_hello(self.state)
        self.queue = []
        self.digest = hashlib.sha256()
        self.fills = 0
        self.rejections = 0
        self.pnl = defaultdict(int)
        self.bought = defaultdict(int)
        self.closed = set()
        self.high_water = CAPITAL
        self.max_drawdown = 0.0

    def account(self):
        return {'cash_lamports': str(self.state.cash), 'positions': [
            {'mint': mint, 'token_amount': str(holding.token_amount),
             'cost_lamports': str(holding.cost_lamports)}
            for mint, holding in sorted(self.state.positions.items())]}

    @staticmethod
    def buy_tokens(curve, amount):
        return min(curve.real_token_reserves,
                   curve.virtual_token_reserves * amount
                   // (curve.virtual_quote_reserves + amount))

    def close(self, mint, amount, charge_fee=True):
        state = self.state
        curve = state.curves[mint]
        holding = state.positions[mint]
        value = _mark_value(curve, amount)
        gross = min(curve.real_quote_reserves,
                    curve.virtual_quote_reserves * amount
                    // (curve.virtual_token_reserves + amount))
        fee = TX_FEE if charge_fee else 0
        state.cash += value - fee
        self.pnl[mint] += value - fee
        cost = holding.cost_lamports * amount // holding.token_amount
        holding.token_amount -= amount
        holding.cost_lamports -= cost
        curve.virtual_token_reserves += amount
        curve.real_token_reserves += amount
        curve.virtual_quote_reserves -= gross
        curve.real_quote_reserves -= gross
        if holding.token_amount == 0:
            del state.positions[mint]
            self.closed.add(mint)
        self.fills += 1

    def settle(self, slot, all_remaining=False):
        remaining = []
        for due, order, expected in self.queue:
            if due > slot and not all_remaining:
                remaining.append((due, order, expected))
                continue
            state = self.state
            mint = order['mint']
            curve = state.curves.get(mint)
            state.pending.pop(order['client_id'], None)
            # Every sent order pays the transaction fee, including rejects.
            reason = None
            if curve is None:
                reason = 'not_in_universe'
            elif curve.complete:
                reason = 'token_complete'
            elif order['side'] == 'buy':
                amount = int(order['quote_lamports'])
                curve_fee = amount * CURVE_FEE_BPS // BPS
                tokens = self.buy_tokens(curve, amount)
                if amount > state.max_buy_lamports(mint):
                    reason = 'max_order_size'
                elif mint not in state.positions and len(state.positions) >= 5:
                    reason = 'max_open_positions'
                elif state.cash < amount + curve_fee + TX_FEE:
                    reason = 'insufficient_cash'
                elif tokens <= 0 or tokens * BPS < expected * (BPS - order['max_slippage_bps']):
                    reason = 'max_slippage'
                else:
                    cost = amount + curve_fee + TX_FEE
                    state.cash -= cost
                    holding = state.positions.setdefault(mint, Holding(0, 0))
                    holding.token_amount += tokens
                    holding.cost_lamports += cost
                    curve.virtual_token_reserves -= tokens
                    curve.real_token_reserves -= tokens
                    curve.virtual_quote_reserves += amount
                    curve.real_quote_reserves += amount
                    self.bought[mint] += amount
                    self.pnl[mint] -= cost
                    self.fills += 1
            else:
                amount = int(order['token_amount'])
                holding = state.positions.get(mint)
                if holding is None or amount > holding.token_amount:
                    reason = 'insufficient_tokens'
                elif _mark_value(curve, amount) * BPS < expected * (BPS - order['max_slippage_bps']):
                    reason = 'max_slippage'
                else:
                    self.close(mint, amount)
            if reason is not None:
                state.cash -= TX_FEE
                self.pnl[mint] -= TX_FEE
                self.rejections += 1
        self.queue = remaining

    def mark_equity(self):
        equity = self.state.cash + sum(
            _mark_value(self.state.curves[mint], holding.token_amount)
            for mint, holding in self.state.positions.items())
        self.high_water = max(self.high_water, equity)
        self.max_drawdown = max(self.max_drawdown,
                                (self.high_water - equity) / self.high_water * 100)

    def run(self, events):
        for seq, (slot, grouped) in enumerate(groupby(events, key=lambda event: event['slot'])):
            batch = {'type': 'batch', 'seq': seq, 'slot': slot,
                     'events': list(grouped), 'fills': [], 'marks': [],
                     'account': self.account()}
            self.state.apply_batch(batch)
            # Market updates precede latency settlement; decisions see settled accounts.
            for mint in sorted(self.state.positions):
                if self.state.curves[mint].complete:
                    self.close(mint, self.state.positions[mint].token_amount)
            self.settle(slot)
            self.state.account = self.account()
            orders = self.state.to_orders(self.strategy.on_batch(self.state, batch))
            self.digest.update(json.dumps([seq, orders], separators=(',', ':'),
                                          ensure_ascii=False).encode('utf-8'))
            self.digest.update(b'\n')
            for order in orders:
                curve = self.state.curves[order['mint']]
                expected = (self.buy_tokens(curve, int(order['quote_lamports']))
                            if order['side'] == 'buy'
                            else _mark_value(curve, int(order['token_amount'])))
                self.queue.append((slot + 2, order, expected))
            self.state.record_orders(orders)
            self.mark_equity()
        # Drain in-flight orders against the last available reserves, then flatten.
        self.settle(self.state.slot + 2, all_remaining=True)
        for mint in sorted(self.state.positions):
            self.close(mint, self.state.positions[mint].token_amount)
        self.mark_equity()
        self.state.account = self.account()
        self.strategy.on_done(self.state, {'type': 'done', 'seq': self.state.seq + 1,
                                           'account': self.account()})
        net = self.state.cash - CAPITAL
        qualifying = sum(self.bought[mint] >= LAMPORTS // 100
                         for mint in sorted(self.closed))
        best = max(self.pnl.values(), default=0)
        return {'action_sha256': self.digest.hexdigest(),
                'net_pnl_sol': net / LAMPORTS,
                'distinct_coins_traded': len(self.bought),
                'qualifying_round_trip_coins': qualifying,
                'fills': self.fills, 'rejections': self.rejections,
                'max_drawdown_percent': self.max_drawdown,
                'winning_coins': sum(value > 0 for value in self.pnl.values()),
                'net_pnl_excluding_best_coin_sol': (net - best) / LAMPORTS,
                'qualifies': net > 0 and qualifying >= 20 and self.max_drawdown <= 50}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--events', type=Path, default=DEFAULT_EVENTS)
    parser.add_argument('--output', type=Path, default=None)
    args = parser.parse_args()
    summary = json.dumps(Replay().run(load_events(args.events)), sort_keys=True)
    print(summary)
    if args.output is not None:
        args.output.write_text(summary + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
