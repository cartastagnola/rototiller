# Blockchain milestones

Notable events on Chia mainnet: incidents, forks, protocol changes. Each entry gives the
heights so the blocks can be looked up in the explorer. Oldest first.

## 2021-05-09: chain stall from negative coin amounts

Seven weeks after mainnet launched (2021-03-19).

| | |
| --- | --- |
| Start | after height **255,105**, 2021-05-09 12:48 UTC (05:48 PDT) |
| Worst | heights 255,105–255,144 (12:48–15:31 UTC): 39 blocks in 2 h 43 min, ~250 s per block (target 18.75 s, ~13× slower), with two stops of 50 min and 47 min with no transaction block |
| End | ~20:00 UTC, height ~255,600; slightly slow (~21 s) until 2021-05-10 ~10:00 UTC |
| Length | ~7 hours badly slow, ~500 blocks made instead of ~1,380 (~880 blocks missing) |
| Fix | [v1.1.5](https://github.com/Chia-Network/chia-blockchain/releases/tag/1.1.5), 2021-05-09 16:37 UTC: "No negative amounts" ([#4294](https://github.com/Chia-Network/chia-blockchain/pull/4294), commit `5d3d4bbef`) ([changelog](https://github.com/Chia-Network/chia-blockchain/blob/main/CHANGELOG.md#115-chia-blockchain-2021-05-09)) |

**What happened.** An attacker broadcast spend bundles that created coins with negative
amounts. The `uint64` constructor did not check for negative values, so nodes accepted
these spends into their mempools. Blocks that included them passed validation, but
they could not be added to the chain, because a negative value does not serialize as a
`uint64`. Farmers kept making blocks that never joined the chain, so the chain almost
stopped.

| Period (UTC) | Blocks/hour | Seconds per block |
| --- | --- | --- |
| Normal (May 8) | ~210 | ~17 |
| May 9 12:00 (stall starts at 12:48) | 162 | 36 |
| May 9 13:00 | 10 | 146 |
| May 9 14:00 | 25 | 214 |
| May 9 15:00 | 28 | 61 |
| May 9 16:00–19:00 | 87–130 | 27–44 |
| May 9 20:00 – May 10 10:00 | 114–194 | 18–32 |
| May 10 11:00 onward | 220–275 | 13–16 |

**The fix.** v1.1.5 checks for negative values in the mempool and in block validation.
Upgraded nodes do not disconnect peers that send these invalid blocks (any node 1.1.4
or older); they log a "Consensus error 124…" that can be ignored. So the update was
recommended but not mandatory.

**Note on the start height.** The changelog says the slowdown started "at block 255518
around 6:35AM PDT". In this node's database, block 255,518 is at 19:22 UTC, after the
chain had nearly recovered. The time fits the data instead: 6:35 AM PDT is 13:35 UTC,
and the first block after the 50-minute stop is 255,109 at 13:38 UTC. The changelog's
height looks wrong; the start height above comes from the data.

**How the numbers were measured.** Same method as below: reward-coin timestamps from
`coin_record`, so the per-block time is spread over the blocks between transaction
blocks.

## 2025-02-14: block slowdown from the mempool fast-forward bug

| | |
| --- | --- |
| Start | height **6,636,167**, 2025-02-15 00:35 UTC (2025-02-14 19:35 EST) |
| Worst | heights ~6,636,306–6,636,330, ~65 s per block (target 18.75 s, ~3.5× slower) |
| End | height ~6,640,100, 2025-02-16 ~10:00 UTC |
| Length | ~33 hours, ~3,930 blocks made instead of ~6,400 (~2,500 blocks missing) |
| Mitigation | [v2.5.1](https://github.com/Chia-Network/chia-blockchain/releases/tag/2.5.1), 2025-02-15: time-out on adding transactions during block creation |
| Fix | [v2.5.2](https://github.com/Chia-Network/chia-blockchain/releases/tag/2.5.2), 2025-02-19: mempool fast-forward fixes ([changelog](https://github.com/Chia-Network/chia-blockchain/blob/main/CHANGELOG.md#252-chia-blockchain-2025-02-19)) |

**What happened.** Block production slowed sharply on the evening of February 14 (US
time). Up to height 6,636,164 blocks came every ~15–20 s. Within the next ~40 blocks the
average went up to 36 s, then 45 s. The worst hour was 02:00 UTC on February 15: 61
blocks, 61 s per block (~3.2× slower). The rate came back slowly. From February 16,
10:00 UTC blocks came *faster* than the target (~14 s) for a while.

| Period (UTC) | Blocks/hour | Seconds per block |
| --- | --- | --- |
| Normal (Feb 11–14) | ~190 | ~18.8 |
| Feb 15 01:00 | 88 | 40 |
| Feb 15 02:00 (worst hour) | 61 | 61 |
| Feb 15 03:00–15:00 | 69–114 | 32–53 |
| Feb 15 16:00 – Feb 16 09:00 | 123–168 | 21–30 |
| Feb 16 10:00 onward | 220–260 | 13.5–16 |

**Cause: mempool fast forward.** The full node's mempool can *fast-forward* a spend of a
singleton. When the coin a pending spend targets is spent in a new block, the mempool
rebases that spend onto the singleton's new latest coin, so the transaction does not
need to be resubmitted. The v2.5.2 fixes show where this went wrong:

- Fast-forward spends were not checked before their spend bundle went into the mempool.
  The fix makes sure every fast-forward spend in a bundle would still have an unspent coin
  ([#19272](https://github.com/Chia-Network/chia-blockchain/pull/19272)).
- Processing a fast-forward spend changed the mempool item it started from. The fix
  builds the new item from a copy
  ([#19273](https://github.com/Chia-Network/chia-blockchain/pull/19273)).
- A bundle made *only* of fast-forward spends was accepted. Such a bundle could never be
  evicted, because nothing else in it could be included in a block or be invalidated.
  These bundles are now rejected
  ([#19276](https://github.com/Chia-Network/chia-blockchain/pull/19276)).

The v2.5.1 mitigation
([#19134](https://github.com/Chia-Network/chia-blockchain/pull/19134)) added a time-out
for adding transactions during block creation. That points to slow block creation by
farmers as the way the bug held the chain back.

**How the numbers were measured.** Heights and timestamps of the reward (coinbase) coins in
`coin_record` of the node's `blockchain_v2_mainnet.sqlite`. Only transaction blocks carry
a timestamp, so the time is spread over the blocks in between, and the start height is
exact to within a few blocks.

## 2026-08-24: TibetSwap v2 exploit and rescue

| | |
| --- | --- |
| Proof of concept | height **9,193,926**, 2026-08-24 13:23 UTC: the XCH-PIZZA pair drained |
| Report | 2026-08-24 14:56 UTC, to the TibetSwap team |
| Drain and rescue | heights **9,195,065–9,195,584**, 18:51–21:21 UTC: 322 pool actions that are not swaps, in 45 blocks |
| End | height **9,195,775**, 22:16 UTC: TibetSwap's last pair spend (rescue announced complete at 22:22 UTC) |
| Funds | all 367 pairs rescued; 28 pairs (~151.8 XCH and their tokens, under 0.2% of TVL) went to an unknown address and came back on 2026-08-26 |
| After | TibetSwap is not relaunched on Chia; the funds go back to their owners |
| Source | [post-mortem](https://blog.kuhi.to/tibetswap-v2-post-mortem) (published 2026-09-10) |

**What happened.** The swap puzzle of a TibetSwap v2 pair (`swap.clsp`) required one
reserve to grow and the other to shrink, but not the amount given by the user to be
positive. A negative amount turned the trade around, and the 0.7% fee with it. Repeated
swaps on one pair, with flash loans, emptied the reserves. Aurélien Mora (Eal) found the
bug and disclosed it, after a proof of concept on the XCH-PIZZA pair. The team then moved
the reserves of every pair out with the same bug, to give them back. The fix would be a
`(> amount 0)` check, but TibetSwap did not reopen.

**On chain.** In the drain blocks a pair's XCH reserve coin is replaced by coins
up to 1000/7 times bigger, made and spent in the same block (block 9,195,157: 261,315 XCH
on a pair that held 1,829 XCH), while the token reserve barely moves. Read as swaps, these
are trades of hundreds of thousands of XCH. The product of the two reserves, which a swap
of a constant-product pool keeps (it grows only by the fee), jumps by more than 100 times.

**How rototiller treats it.** The price reader (`src/PRICEtiller.py`) leaves out the
TibetSwap spend groups of heights 9,193,926 and 9,195,065–9,195,775
(`resources/prices/exceptions.json`): no pool action, no pool state, no offer side. The 72
TibetSwap swaps in between are real trades and are kept. A TibetSwap swap that changes the
product of its reserves more than 1.5 times is never read as a trade, also outside these
heights.

**How the heights were found.** The TibetSwap actions of heights 9,188,000–9,200,000 read
by `PRICEtiller`, and the block times of `full_blocks`; the post gives times (UTC+3), not
heights.
