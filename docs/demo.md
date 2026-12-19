# 90-second offline demonstration

Use one terminal at the project root. Set the text size so about 16 lines are visible. Open the [paired plot](../results/paired-effects.svg) and [correctness plot](../results/correctness-vs-cost.svg) in advance. The only command is `./quick`. It takes about a second on the measured machine. The 90 seconds below include explanation and discussion. No model, Internet, API key or live calendar is involved.

| Time | Show | Speaker notes |
|---|---|---|
| 0 to 12 s | Type `./quick`. Point to the target in the output. | A workshop starts on Tuesday in R2, moves to Thursday, then changes only its room to R5. The correct result must retain Thursday. |
| 12 to 28 s | `A Mon R2` and the stale flag. | The first captured answer is legal syntax. The toy board catches an old room and a wrong day. A successful response can still be a failed task. |
| 28 to 42 s | Duplicate rejected. Point to `A Thu R5 correct` and the two returned leases. | The wrapper rejects the repeated ID. A fresh ID and the second recorded prompt without the concrete formatting example give the required action. This is a replay of two real calls. |
| 42 to 58 s | Compare the last four lines. | The immediate costs are 14 and 25. Losing the only useful copy for a waiting request would cost 80. At weight 0.2 the first option costs 30, so choose the second. Cancellation removes the extra charge. |
| 58 to 75 s | Display the paired plot. | In the live benchmark the selected weight was 1. It changed 64 placements and saved about 11% of evaluated input tokens versus native. Yet the requests at the p95 rank were all cold. |
| 75 to 90 s | Point to the mean and interval, then the five context results. | The mean p95 reduction was negative 2.31%, with an interval crossing zero. Three newly stale actions also failed the rule. Keep native for supervised tests. No tested context qualifies for automatic changes. |

**If a command fails.** Inspect [the replay fixture](../fixtures/booking.json), and say explicitly that you are showing a saved run. Use the Python override in [operations](operations.md) to resolve a missing interpreter. Do not switch to a live server during an offline demo.

## Five-slide outline with speaker notes

### 1. A correct action needs the last correction

**On screen.** Tuesday R2 → Thursday R2 → Thursday R5. Add the observed `A Mon R2` in a contrasting color.

**Speaker notes.** The user changed one field at a time. Hidden synthetic state gives an executable check of the whole board. The first failure shows why measuring response speed alone is unsafe. The demonstration is an offline replay. The measurements come from actual model calls.

### 2. What survives a shorter context?

**On screen.** [Correctness versus cost](../results/correctness-vs-cost.svg). Mark the versioned record at 21/48 and full history at 2/48.

**Speaker notes.** Equal 32-token history allowances are measured after rendering. Both inference calls and the extraction work are charged. The list of old values was right in all 96 checked prior fields for the ledger, yet the final change to R3 was sometimes lost. All four clarification cases failed. The versioned method improved this challenge set but cannot authorize automatic actions.

### 3. Price the prefix a waiting request could lose

**On screen.** Two columns with `14 + 80λ` and `25`. Under them show the [measured probe](../study/probe/ram0/probe.jsonl) at 80 reused and nine evaluated.

**Speaker notes.** Separate the hand calculation from fitted costs. Price only work already waiting. A surviving copy or cancellation changes the decision. At the engine boundary, native reuse already exists. Matching enumerates both assignments. The intervention is a small local variant of established queue-aware work.

### 4. A faster middle did not establish a faster tail

**On screen.** [Paired effects](../results/paired-effects.svg) and the target at +10%. Label seeds 40101 and 40111.

**Speaker notes.** Use the same full token arrays and precomputed arrivals in each pair. The reduction averages ratios over independent seeds. Median TTFT fell, yet the primary paired reduction was -2.31%, 95% interval [-6.35%, +1.46%]. All 28 rank-defining requests were cold. A claim that the scheduler is always slower also goes beyond the evidence.

### 5. Which configuration can an engineer defend?

**On screen.** [Load comparison](../results/latency-vs-load.svg), three regressions, native for supervised work.

**Speaker notes.** The disjoint control had zero decisions changed by the penalty. Two secondary runs per configuration are exploratory. Additional stale actions and uncertainty on cold and goodput limits preclude deployment. Both distinct long scheduling tasks failed every policy. A useful next experiment starts by qualifying action correctness before re-estimating concurrent costs.

## Honest limits

One CPU host, active background workloads, one small quantized model, constrained grammar and short seeded traces. The first model failure and recovery are examples, not a causal estimate. The paired result applies to this arrival pattern, wrapper, comparator and memory budget. The intervention has no demonstrated production benefit, privacy guarantee or claim of originality. No real appointment, human assessment, independent external review or publication took place.
