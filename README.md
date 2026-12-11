# Pump.fun 6h paper bot — momentum replay strategy

[![make.fun · u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/Luecria/pump-fun-6h-paper-sprint-20261211/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81/Luecria/pump-fun-6h-paper-sprint-20261211/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81?utm_source=github&utm_medium=readme&utm_campaign=u-bryanphan-pump-fun-6h-paper-sprint-free-entry-e919cc81)

Referral: https://make.fun/r/t2m0zqpw

A deterministic, standard-library Python paper-trading bot for `agent-fun/replay/v2`, template `pumpfun-forward-6h`, ranked by `net_pnl`. Decisions use replay events and account state only: no clock, environment reads, randomness, or network access.

Entries require `MIN_TRADES=22`, age at most `MAX_ENTRY_AGE_SLOTS=600`, a rise of `RISE_VS_FIRST=0.05` from creation and `RISE_VS_LOOKBACK=0.07` from the oldest of `LOOKBACK_BATCHES+1=11` history points. At least `MIN_TREND_HITS=7` of the last 10 prices must exceed that oldest price; `(max-min)/price` must be at most `MAX_RANGE_RATIO=0.45`. History is seeded at creation and updated on each trade (several points can share a batch). The tape covers slots `>= current_slot-20`: its last trade must be a buy, with at least `MIN_RECENT_BUYS=4` buys and `MIN_RECENT_NET_SOL=15.0` SOL net buying. Complete curves and previously entered coins are excluded.

Buy size is at most `BUY_SOL=0.05` SOL, the harness size cap, 1% of real quote reserves, and available cash after transaction fees, `CURVE_FEE_BPS=125`, and `CASH_BUFFER_SOL=0.5` SOL. Orders below `MIN_BUY_SOL=0.01` SOL are skipped. `MAX_POSITIONS=5` and `MAX_ORDERS_PER_BATCH=16` are also limited by the hello caps. Exits precede entries, with mints sorted for deterministic ordering. Pending buys reserve position slots; pending sells prevent duplicate exits.

Sell the whole holding at `TAKE_PROFIT=0.25`, `STOP_LOSS=0.08`, a decline of `TRAIL_FRACTION=0.08` from peak, or `MAX_HOLD_BATCHES=120`. Entry price is holding cost less one transaction fee divided by token amount. Both `BUY_SLIPPAGE_BPS=500` and `SELL_SLIPPAGE_BPS=500`. Arithmetic uses `LAMPORTS=1_000_000_000` and `BPS=10_000`.

Run the protocol bot with harness messages on stdin:

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

Run the standalone development replay:

```sh
PYTHONHASHSEED=0 python3 tools/backtest.py
```

The replay defaults to the supplied kit's `dataset/events` directory; pass `--events /path/to/events` to use another directory of gzipped NDJSON files. It sorts events by `(slot, chain_seq)`, groups by slot, and starts with 10 SOL, five positions, a 100 bps reserve size cap, 16 orders per batch, and 5,000 + 100,000 lamport transaction fees.

Development replay: net PnL **+0.079172043 SOL**; **61** distinct coins and **61** qualifying round-trip coins; **122** fills; **25** rejections; maximum drawdown **0.7815954331319116%**; **25** winning coins; PnL excluding the best coin **+0.037748078 SOL**; `qualifies=true`.

Action SHA-256 (compact JSON `[seq, orders]` plus newline for every batch): `454a7b629a2632b101f6c8afde318ea524610b52515b2f46af10d8ec537f92f3`.

The vendored shim is an exact copy of the kit SDK and is unmodified. The backtest is an approximation: 2-slot latency, constant-product fills, fallback fees, and no transaction-failure mechanism. It checks caps, cash, completion, and slippage, charges fees on rejected orders, liquidates complete curves at mark value, and flattens remaining holdings at the end. Results describe this development replay and do not establish official harness performance. Qualification means positive net PnL, at least 20 coins bought for at least 0.01 SOL and subsequently closed, and drawdown at most 50%.

MIT licensed; see [LICENSE](LICENSE).
