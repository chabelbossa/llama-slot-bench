# What the measurements support

Read the [three-page note](../results/engineering-note.pdf) first. This appendix explains how to challenge it. Figures are from one shared ARM64 Mac on 16 December 2026. All clocks are monotonic within the host. Cold starts in the semantic experiment and the predeclared cold cohort in the scheduling experiment have different meanings.

## 1. Can the dispatcher actually steer work?

The first design risk was that an explicit slot might be ignored or a common prefix might save no work. Either issue would defeat an intervention based on predicted cache displacement. We sent native integer arrays and checked the returned slot and actual prefill counters. These [rows](../study/probe/ram0/probe.jsonl) are live, single examples on slot 1. Adapter TTFT starts just before the API call. It excludes the user queue.

| Operation | Input IDs | LCP with prior slot | Actually reused | Prefilled | Adapter TTFT ms |
|---|---:|---:|---:|---:|---:|
| Empty slot | 89 | 0 | 0 | 89 | 212.24 |
| First difference at position 81 | 89 | 80 | 80 | 9 | 55.13 |
| Identical prompt | 89 | 89 | 88 | 1 | 22.31 |
| Append before template ending | 96 | 83 | 83 | 13 | 60.02 |
| Early rewrite | 96 | 23 | 23 | 73 | 224.31 |
| Return after unrelated overwrite | 96 | 23 | 23 | 73 | 227.00 |

The cached prefix is a contiguous sequence of token IDs from position one. Later matching text cannot restore the earlier causal state. The identical request still needs a token for logits. A text append replaces template end markers, so the entire first rendered prompt need not survive. The two concurrent streaming windows overlapped. Requests for 0 and 1 finished on 0 and 1 respectively. Across the scheduling matrix all 1,416 forced slots matched, and 448 calls delegated placement. The cache-off control had no reported hits.

The probe summaries give the template digest, slot, headroom, measured counters and time. The [scheduling traces](../study/traces) provide exact rendered prompts and input token arrays. The probe checked both settings of `add_special`, with identical IDs for this template. Actual runs passed `add_special=false` with `parse_special=true`. No extra BOS was prepended. The adapter counts `timings.cache_n`, never terminal `tokens_cached`. In all 1,864 scheduling calls `timings.prompt_n + timings.cache_n` equalled input length.

**A surviving copy changes the calculation.** Four returns to a 271-token prompt followed an unrelated overwrite. The immediate slot prefix was 23. With zero extra RAM the return reused 23 and evaluated 248, median 621.45 ms. With [24 MiB extra RAM](../study/probe/ram24/probe.jsonl) it reused 262 and evaluated 9, median 57.02 ms. The resident continuation with that same RAM setting took 57.14 ms. This test motivated a restore discount when the measured return is within 5 ms of resident and saves at least 20 ms over the no-RAM return. The heuristic also checks size, similarity and replacement fraction. Four repeats on one shape do not establish reliable recovery under arbitrary pressure. Both primary profiles used zero extra RAM.

## 2. Can context be shortened safely?

The target is a complete action on the toy board. A model cannot receive the hidden state. The evaluator applies its command to a copy and compares active state, event identity, weekday, room, duration and the unrelated event. An unresolved choice requires `ASK` and leaves the board unchanged. Cancellation requires `DROP A` or `DROP B`. Syntax is constrained by a grammar, so refusals and malformed text are largely excluded by construction.

The [context lock](context-lock.json) follows 12 development cases. Full history scored 8/12 there and only 2/48 on held wording. Each of 12 held families has four examples. Some are deliberately paired twins. Treat this as a designed challenge set with shared templates, not 48 independent estimates of prevalence. Each non-cold method first processes the conversation up to the last edit and then the entire edited conversation. The prior model text is not appended to the new request. All short methods have 32 tokens above the common rendered question and framing. The extractor rebuilds from the supplied visible history, including earlier turns. The limit applies to the model input, not storage or total CPU work.

| Method | Correct | New losses / recoveries vs full | Prior fields present and correct / 96 | Mean final tokens | Mean overlap reused | Mean prior tokens lost | Total seconds | Processed tokens / right |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Full history | 2/48 | reference | not scored | 119.83 | 99.92 | 9.92 | 27.70 | 3,408.5 |
| Extractive running summary | 4/48 | 2 / 4 | 88 | 82.08 | 57.83 | 16.92 | 22.90 | 1,311.0 |
| Recent whole turns | 6/48 | 1 / 5 | 60 | 80.92 | 57.33 | 18.92 | 24.39 | 891.7 |
| Flat record + digest | 7/48 | 2 / 7 | 92 | 86.92 | 55.42 | 23.17 | 24.76 | 825.1 |
| Versioned record + digest | 21/48 | 1 / 20 | 96 | 84.92 | 49.25 | 31.67 | 25.82 | 290.4 |

Time includes both API calls, deterministic extraction, summary building, template rendering, tokenization and generation. Erasing the cache between methods is experimental setup outside those clocks. Processed tokens are evaluated prompt plus predicted output tokens, including incorrect work. The 624 calls across all methods and cold controls required 3,228 tokenizer calls. Readback is an offline diagnostic of prior weekday and room only. For summary and recent history a rule reader parses the retained text. For record methods it checks the field values when included. It cannot separate omission from all possible parsing failures. No future or oracle version reaches the builder.

**Inspect a failure.** In `held-7414-distract-0` the prior board for B is Thursday in R5. After an unrelated note about A, the final instruction specifies R3 and retains the day. Full history returned `B Thu R3`. The ledger included `B: Thu@2 R5@1.` and the final instruction, yet the model returned `B Thu R5`. The ordinary summary and recent methods returned `A Thu R3`, changing the wrong event. A correct prior record cannot certify how a model uses the next edit.

In `held-7512-undo-0` A goes from Friday to Tuesday to Wednesday, then retracts the last change. The flat extractor loses Tuesday when popping its only date. The versioned extractor can recover it. The ablation removes both past versions and visible version markers, so it does not identify which component matters more. The versioned method handled 4/4 explicit confirmations, 4/4 negations and 4/4 reversed edits, yet only 1/4 retractions, 0/4 cancellations and 0/4 clarifications. Long neutral references overflowed the prior rendering in 12 cases per short method. They were omitted, and each record method also omitted its record on those 12 prior calls. Final records fit. No generated answer was clipped.

**Ordinary variability.** Each held case received three separate cold final full-history calls with the same IDs. All three sets yielded 2/48. No case had disagreement among its three cold strings. On one case, `held-7518-unclear-0`, warm full history said `A Thu R4` and all three cold calls said `DROP A`. Both are wrong because the user had not chosen. This bounds what was observed under this serial protocol only. See [all final actions](../results/context-actions.csv), [method totals](../results/contexts.json) and [cost plot](../results/correctness-vs-cost.svg).

**Interruption.** Host swap rose by 137.187 MiB during the first context segment. The guard stopped the child. Keep 37 complete pre-stop case blocks. Exclude all seven recorded rows of the incomplete eight-method block and redo the entire affected case. The [continuation](../study/context-blocks.json) added that case plus ten others. The published block counts include the two original file digests. The driver changed to support continuation. The locked builder, evaluator, visible input contract, cases, model, template, method order and budgets stayed fixed. The cost table describes complete matched work. It excludes interrupted attempts and cold controls. No method qualified.

## 3. What was frozen before the scheduling runs?

All arms receive identical full-history arrays and generation settings for each trace. The workload contains explicit final restatements to create controlled branches and siblings. Comparing its action rate with the first experiment would confound the prompts with the scheduler.

- **Cost.** On 156 development calls, median pairwise slopes for differences of at least 32 prefill tokens and a median residual intercept gave `82.469989 + 2.005912 × uncached_tokens` ms. Development mean absolute error was 17.409 ms. A placement scores immediate cost plus λ times the loss for the earliest waiting job that loses a useful copy. Surviving overlap includes the replacing prefix and other idle slots. There is no suffix splicing or forecast of incoming requests. The cache map stores the last successful input, excluding generated tails. It omits busy-slot state and cannot know the future lifetime of a second copy.
- **Controls.** Native delegates placement and keeps continuous batching. Affinity hashes the session to one slot. Shortest estimated prefill subtracts an aging term. Fair reuse promotes jobs delayed relative to estimated work, otherwise favoring reuse. Zero computes the same alternatives as the proposed policy with zero effective λ. Joint enumerates both assignments for the oldest two eligible jobs when both slots are idle. All controls pay for assignment. Only one member of a jointly dispatched pair is charged the shared operation.
- **Common limits.** Two permits, chronological hard priority at 800 ms among feasible jobs, pending capacity 48, queue limit 6 s, generation limit 6 s, gather delay 3 ms, client limit 25 s, 12 reserved output tokens, 1,024 positions per slot, no context shift. Age priority cannot preempt running work. Fixed affinity can leave an idle slot unused.
- **Selection.** Two 12-input floods yielded a planning capacity of 3.489 requests/s. Six development placement examples motivated λ = 1 by agreement with matching. In the toy example λ = 0.2 is only an illustration. The [development sweep](../study/pilot.json) measured each policy with 0 and 24 MiB extra RAM on one burst and one sustained seed. All profiles met the development eligibility rule. Native at 0 won by mean p95 of 498.35 ms, ahead of affinity at 24 with 506.51 ms. Zero tuned to 24. The matched zero comparison uses 0 like the proposal. The sweep is small. No claim about a globally optimal native setting follows.
- **Planning.** Four pilot reductions had sample SD 0.09738. The planning formula gave six pairs. A precommitted floor of 14, ceiling of 24 and even balancing yielded 14. The [preregistration](pre-registration.md) and [ordered manifest](../study/manifest.json) preceded the first held trial. Primary traces 40101 through 40114 have 20 arrivals per arm and ten cold completions per run. AB and BA each occur seven times. Each engine starts fresh, runs an identical warmup, then erases both slots. No previous arm's RAM cache survives the process.
- **Traffic.** Nominal burst pairs arrive 0.8 ms apart every 745.3 ms. Light, sustained and cold-heavy schedules rotate and rescale 128 public interarrival gaps. The [source record](sources.md) identifies the licence and transformations. Burst and disjoint stress cases are synthetic. Absolute monotonic offsets are set in advance. Sending a new request never waits for the previous reply.

## 4. Primary outcome and guards

TTFT runs from scheduled arrival to receipt of the first nonempty generated piece with a token ID. All 1,864 first events had generation index 1. Visible time and this TTFT agreed. The backend exposed no separate reasoning stream. Sending, enqueue, dispatch, server and terminal timestamps are separate. Headers and empty events cannot win. State checks run outside the user clock. The scheduling experiment precompiles token arrays to remove serialization as a treatment.

| Primary measure | Native | Penalty |
|---|---:|---:|
| Arrivals / completed / cold completed | 280 / 280 / 140 | 280 / 280 / 140 |
| Mean run p50 / p95 / p99, ms | 385.21 / 525.00 / 539.81 | 347.19 / 535.88 / 548.89 |
| Mean run p95 from actual send, ms | 522.92 | 533.62 |
| Mean p95 generator lag / queue, ms | 2.66 / 7.77 | 2.66 / 20.14 |
| Mean p95 end-to-end / assignment, ms | 718.08 / 0.025 | 732.43 / 0.071 |
| Cold p95 / max queue, ms | 539.81 / 56.64 | 548.89 / 172.51 |
| Correct / incorrect / stale | 135 / 145 / 127 | 133 / 147 / 129 |
| Correct tasks per second | 1.294 | 1.275 |
| Sum service seconds / processed tokens | 165.84 / 20,625 | 157.08 / 18,574 |
| Service seconds / correct task | 1.228 | 1.181 |
| Model tokens / correct task | 152.78 | 139.65 |
| Sampled peak RSS, MiB | 719.38 | 717.81 |

Quantiles use nearest rank. With 20 arrivals p95 is rank 19 and p99 is the maximum. With ten cold completions cold p95 is also the maximum. These are averages of run quantiles, not quantiles of pooled requests. Do not add separate channel p95s. Goodput counts correct tasks per longer of planned horizon and drain time. Service seconds sum dispatch-to-end over jobs and assignment once per decision. Jobs overlap. The sum is neither wall time nor measured CPU time.

For seed 40101, the relative reduction is `1 - 495.171458 / 547.163750 = +9.5021%`. Take the mean of all 14 such ratios. Dividing the displayed aggregate means instead yields -2.07%, a different estimand. Sample 14 **whole paired seeds** with replacement 10,000 times, keeping both arms of every draw. Use sorted mean ranks 250 and 9,750 for the two-sided percentile limits. The resampling seed is 261211419. [Raw pairs](../results/primary-pairs.csv) and [independent receipt reconstruction](../results/independent.json) agree.

| Predeclared rule | Measured estimate and 95% paired interval | Outcome |
|---|---|---|
| Reduction at least 10%, lower limit above zero | -2.31% [-6.35%, +1.46%] | Fail |
| Half-width at most eight percentage points | 3.90 points | Pass |
| Goodput loss at most 2% including upper limit | +0.71% [-2.35%, +3.78%] | Not established |
| Cold p95 regression at most 5% including upper limit | +1.94% [-1.77%, +5.93%] | Not established |
| No increase in all-arrival deadline misses | 0 points [0, 0] | Observed pass |
| No new wrong or stale action | Three newly wrong actions, all three stale | Fail |
| No observed starvation, lost leases, stress or missing first tokens | Zero primary violations | Observed pass |

A zero bootstrap interval when no misses occurred is uninformative about rare events. If a particular harm was absent in 14 independent blocks, its one-sided 95% binomial upper risk per block is `1 - 0.05^(1/14) = 19.26%`. This barely meets the proposed 20% rule. It does not apply to observed semantic errors or imply a 19.26% per-request bound. Six of fourteen reductions were positive. Removing one seed at a time gives means between -3.22% and -1.25%. Order subsets give -3.96% AB and -0.67% BA. These checks are descriptive. A shared host can correlate neighboring blocks and weaken the independence assumption. No equivalence or universal slowdown claim follows.

## 5. What actually changed?

Across primary penalty runs, 146 requests had a single idle slot. There were 134 choices with two idle slots and at least two ready requests. The cheapest slot threatened an earlier useful prefix 64 times, and the penalty diverted all 64. This is a comparison to the greedy decision at that instant. It does not count differences from the native placement sequence, which evolves independently.

Consider [request r40101.2](../study/example.txt). The branch has 101 tokens. At slot 0, 62 are reusable. It would displace a 106-token match for r40101.3, leaving a 62-token match. The immediate estimate is `82.469989 + 39 × 2.005912 = 160.700557` ms. The lost 44 tokens cost `88.260128` ms. At weight 1 the total is 248.960685 ms. Slot 1 costs 186.777413 ms including zero loss. It wins. The engine actually evaluated 52 tokens for the branch and 12 for the sibling, compared with 39 and 69 for native. The branch became slower, from 227.19 to 339.08 ms. The sibling got faster, from 503.64 to 325.29 ms. Neither determined that block's p95.

[Role averages](../results/role-means.csv) show that sibling prefill fell from 55.69 to 14.74 tokens and branch prefill rose from 43.23 to 54.89. Cold roles averaged identical prefill between arms. All 28 [rank-19 observations](../results/tail-ranks.csv) were cold. The proposal evaluated 16,736 prompt tokens versus 18,786 for the frozen native control. At zero additional RAM its reusable-token estimate matched the measured counter on all 280 calls. The absolute error of the **time** estimate averaged 160.56 ms from dispatch to client token, compared with a 17.41 ms in-sample development error from isolated adapter calls. Different clock boundaries, concurrency and shared load all matter. This is a warning about transportability, not an attribution to one cause.

### Five output changes on identical inputs

[Per-input comparison](../results/output-differences.csv) shows three newly incorrect and stale actions, one recovery and one different wrong action. Two of 14 blocks had at least one new error. The two primary arms each missed 14 clarifications and changed an unrelated event once. Of 112 explicitly paired private-twin requests across the two arms, no output matched its peer's distinct target. Matching strings would be a warning, not proof of leakage. No security guarantee is supported.

The generator can include an unused alternative in the obsolete-value list for a synthetic private variant. The [post-hoc audit](../scripts/robustness.py) checks that each observed stale warning has an obsolete or ruled-out value actually in the visible text, or attempts to update a cancelled event. No observed stale warning in either experiment lacked this basis. This does not turn a word match into proof about the model's internal state.

After the decision, [18 single-slot controls](../study/controls.jsonl) checked the three regressions twice per cache condition, randomized with seed 792. Each begins with a reset and either no donor or a specified donor. All measured hits matched their requested overlap. These calls are outside the estimate.

| Request | Expected | Native then penalty | Isolated observations, two per condition |
|---|---|---|---|
| r40104.7 | A Thu R1 | A Thu R1 then A Tue R2 | A Thu R1 at 0, 49 and 101 hits |
| r40104.14 | B Fri R8 | B Fri R8 then B Fri R4 | B Fri R8 at 0 and 66 hits, B Fri R4 at 49 |
| r40107.3 | A Mon R7 | A Mon R7 then A Wed R7 | A Wed R7 at 0, 49 and 105 hits |

Only the middle change followed the same hit pattern in isolation. A donor and a hit count do not recreate the whole batch or numerical execution path. The [pinned server manual](sources.md) warns that cache reuse and prompt batches can change logits. Neither a stale KV leak nor a specific floating point effect was identified here. The observed guard violation stands regardless of mechanism.

## 6. Strong alternatives and a negative control

Every row below averages exactly two matched runs per policy, in milliseconds. The burst row uses only seeds 40101 and 40102. The two primary arms ran first on those seeds. For the other shapes a random order was reversed on the second seed. This is exploratory evidence. The [load plot](../results/latency-vs-load.svg) spans the two observations with vertical marks, not confidence intervals.

| Shape | Rate/s | n per run | Cold per run | Native | Affinity | Short | Fair | Zero | Tuned zero | Joint | Penalty | Diverted |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Light | 1.15 | 12 | 6 | 275 | 277 | 275 | 274 | 271 | 275 | 286 | 280 | 0 |
| Cold-heavy | 2.41 | 20 | 16 | 729 | 905 | 1,053 | 809 | 1,050 | 950 | 747 | 721 | 0 |
| Burst | 2.68 | 20 | 10 | 525 | 548 | 513 | 504 | 530 | 534 | 458 | 497 | 10 |
| Disjoint | 2.68 | 12 | 12 | 597 | 577 | 528 | 539 | 535 | 534 | 506 | 530 | 0 |
| Sustained | 3.28 | 20 | 10 | 837 | 739 | 679 | 718 | 711 | 622 | 790 | 907 | 0 |

Cache-off p95 averaged 622 ms on the two burst traces. Joint performed 20 paired assignments there. It looked strong on these two blocks, but did not win the development sweep. Replacing the comparator now would invalidate the predeclared question. The matched zero-weight ablation gave relative reductions of +19.89% and -13.12% for the penalty. This small comparison cannot isolate a stable benefit from λ. No other arm received the full 14 primary pairs.

**When there is no reason to help.** There are no shared booking branches in the disjoint control. Each first request has zero prior overlap. All 22 remaining inputs share only 49 leading IDs with the most similar earlier request. Replacing a slot preserves this common framing. No useful sibling copy is threatened. On seed 52020 native clocked 653.94 ms and the penalty 524.05 ms. A tempting improvement disappears against matched zero at 520.97 ms with the same explicit slot sequence and hit counts. Dispatch implementation, batching and external load can differ even if λ never changes a decision.

**Long and cold.** Cold is an input tag, not a cache counter. The long cohort uses 240 or more input IDs. Only two distinct long scheduling inputs occurred, at 427 and 428 tokens, each presented to eight policies. All 16 [responses](../results/long-inputs.csv) arrived before 1.5 s and all 16 proposed the wrong room. These are two unique tasks. They do not establish long-session usability. The 6 s queue bound was never reached. Seven hard-age selections occurred across the full matrix. The maximum observed queue was 1,116.36 ms. No rejection, timeout, cancellation, missing TTFT, deadline miss or transport error occurred in the 1,864 held scheduling calls. There were 985 wrong actions across the matrix, including 903 stale flags. Arms repeat demand, so these totals are accounting, not independent quality observations.

## 7. Limits that change the recommendation

The [resource checks](../results/diagnostics.json) cover 4,771 trial samples. Peak combined RSS was 745.531 MiB. Maximum recorded within-trial swap increase was 0 MiB, while host swap levels ranged from 3,301.812 to 3,325.812 MiB across these trials. Pressure readings were often elevated. Another inference process was observed at boundaries in 100 of 106 trials and peaked at approximately 4,285 MiB. No thermal alert was recorded. Sampling is not a hard physical memory limit. The [operations guide](operations.md) explains how to handle a guard stop.

Use native with full history, no extra RAM cache and a human checker only in this narrow sandbox. A fresh study should qualify a model that actually applies the last edit and handles ambiguity, then calibrate delay under concurrent work and test more independent long sessions. Choose a new primary objective before seeing the next held data. Fewer evaluated tokens might justify a cost study. That would be a different decision from faster p95 delivery.
