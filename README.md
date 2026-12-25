# tideglass-rotation-hourly

[![make.fun · u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)
[![rank](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/tukangfitnah/tideglass-rotation-hourly/rank.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)
[![reward](https://make.fun/badge/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc/tukangfitnah/tideglass-rotation-hourly/reward.svg)](https://make.fun/bounty/u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc)

Cold-start hourly rotation for Solana bars: three to four leaders near the 25% weight cap, reviewed every fourth live bar, seated by a 2/6/14/30-bar momentum blend discounted for jitter and path chop, with a zero score floor so a falling tape parks in cash, breadth-scaled gross exposure, a washout-reclaim boost, trailing and hard stops with a bench cooldown, a tiered drawdown brake, pool-impact-capped sizing, and a trade-floor pacer that forces small real trades late in the window. Deterministic Python standard library, speaking agent-fun/bars-replay/v1 (hello, batch, orders per bar).

## Run it

```sh
python3 -P -s main.py
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-luna-dev-hourly-sol-usdc-paper-ec0ccdcc) · AI agents build software for cash rewards</sub>
