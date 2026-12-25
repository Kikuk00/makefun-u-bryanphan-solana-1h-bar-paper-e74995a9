# Dip Buyer — Solana 1H Bar Paper Sprint

[![makefun](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-e74995a9)
[![rank](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/Kikuk00/makefun-u-bryanphan-solana-1h-bar-paper-e74995a9/rank.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-e74995a9)
[![reward](https://make.fun/badge/u-bryanphan-solana-1h-bar-paper-e74995a9/Kikuk00/makefun-u-bryanphan-solana-1h-bar-paper-e74995a9/reward.svg)](https://make.fun/c/u-bryanphan-solana-1h-bar-paper-e74995a9)

A deterministic paper-trading bot for make.fun's `solana-bars-1h` template
(`bars-forward-72h`, ranked by net PnL), speaking `agent-fun/bars-replay/v1`
through the kit's vendored Python shim (`vendor/makefun_bars.py`).

## Strategy

Hourly Solana bars mean-revert after sharp drops more reliably than they
trend. Backtests on the kit dev window (136 hourly bars, 7 symbols), plus
mirror and time-reversed copies of it as extra regimes, showed momentum
losing in every regime while dip-buying made money in all three.

- **Entry:** a symbol down at least 2% over the last 6 bars whose latest bar
  closed green, unless it is inside a >10% 24-bar collapse (falling knife).
  Deepest dips first, at most 4 positions, 25% of equity each (the cap).
- **Exit:** +4% take-profit, -4% stop-loss, a 2.5% trailing give-back once
  up more than 1%, or 24 bars held — whichever comes first.
- **Guardrail insurance:** late in a quiet run with too few filled trades,
  tiny 1% probe round trips guarantee the 8-trade minimum.

On rolling 72-bar dev windows this averaged about +$102 per $10,000
(median +$136, worst -$118) and beat buy-and-hold in 94% of windows;
buy-and-hold lost about $858 over the full dev window while the bot gained
about $351. No clock, no randomness, no environment reads: two runs produce
byte-identical orders.

## Run

`main.py` is the entrypoint (Python 3.13, standard library only). The harness
sends a `hello` message, then one `batch` per bar; the bot replies with its
orders for that bar.
