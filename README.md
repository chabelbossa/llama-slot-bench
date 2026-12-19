# Two slots and a correction

Does keeping a useful prompt prefix in memory help the people who wait longest for a reply?

This benchmark runs a local `llama.cpp` server on two CPU slots. A dispatcher can spend a little more time on the current request to keep a prefix available to another request already in the queue. On 14 paired bursts it saved **10.9% of prompt tokens evaluated**. The measured change in p95 time to first token (TTFT) fell short of the 10% improvement target.

| Primary result | Native placement | Prefix protection |
|---|---:|---:|
| Prompt tokens evaluated | 18,786 | 16,736 |
| Mean of run medians | 385.2 ms | 347.2 ms |
| Mean of run p95s | 525.0 ms | 535.9 ms |
| Correct actions | 135 / 280 | 133 / 280 |
| Cold requests at the p95 rank | 14 / 14 | 14 / 14 |

The mean **paired p95 reduction was −2.31%**. Its 95% bootstrap interval, **−6.35% to +1.46%**, leaves the direction of a small effect unresolved. The policy also produced three newly stale actions and recovered one correct answer. For this workload, keep native placement for supervised experiments. Every suggested change to a booking needs a human check.

[Three-page engineering note](results/engineering-note.pdf) · [Results and limits](docs/evidence.md) · [Decision record](docs/decisions.md) · [All 14 pairs](results/primary-pairs.csv)

![Paired reductions in p95 TTFT range from −16.10% to +9.50%. The 95% interval crosses zero and excludes the 10% target.](results/paired-effects.svg)

## Reproduce a failure in under a minute

From the repository root on a POSIX system with Python 3.11 or newer, run the following commands. They use the standard library and bundled data. Only the replay needs a loopback socket.

```sh
./quick
./audit --show r40104.14
```

1. The replay starts with a Tuesday booking in R2. The day moves to Thursday, then only the room changes to R5. The first recorded reply, `A Mon R2`, satisfies the grammar and fails the state check. A duplicate request ID is rejected. A fresh ID and a second prompt give `A Thu R5`. This illustrates one recovery with [recorded pieces](fixtures/booking.json).
2. The audit reads a different case from the scheduling study. Request `r40104.14` needed `B Fri R8`. Native returned that action at 397.720 ms to first token. With prefix protection the first token arrived at 361.685 ms and the answer was `B Fri R4`. Both arms received the same input tokens.
3. The [standalone calculation](scripts/verify.py) reads 560 normalized client receipts, finds the first nonempty generated piece with a token ID, checks input hashes and action strings, then resamples whole trace pairs. **Audit passed** means the numbers agree. **Decision FAIL** means the scheduler missed the engineering criteria.

Use `PYTHON=/path/to/python3 ./quick` or `PYTHON=/path/to/python3 ./audit` to select an interpreter. Replay elapsed time is unrelated to inference latency.

## How the comparisons work

**Context.** A toy board checks the resulting action, unchanged fields and the unrelated event. Across 48 held-out conversations, full history got 2 right, a running summary 4, recent turns 6, a flat record 7 and a versioned ledger 21. The four short methods have the same token allowance. The ledger still lost one action full history got right and missed all four requests for clarification. [Actions](results/context-actions.csv) · [Correctness and cost](results/correctness-vs-cost.svg)

**Scheduling.** A separate workload uses fixed full histories with explicit restatements. Each arm gets the same serialized prompts, arrival times and output budget. The [policy](infer/policy.py) adds a weighted estimate of lost reuse for the first affected waiting request to the current slot cost. A duplicate copy can reduce that penalty to zero. The engine's native selector already uses prefix similarity. Both primary arms share a 3 ms admission window, continuous batching, a 1,024 MiB sampled process budget and zero extra RAM prompt cache.

For seed 40101, the p95 reduction is `1 − 495.171458 / 547.163750 = +9.50%`. For seed 40111 it is −16.10%. The headline averages 14 such ratios. Each p95 is observation 19 of 20 in ascending order, timed from scheduled arrival to the client receiving the first generated token. The 95% interval uses 10,000 whole-pair draws. The full matrix includes 106 trials and 1,864 arrivals. Secondary loads and the two-seed joint placement comparison are exploratory.

[Locked plan](docs/pre-registration.md) · [Run manifest](study/manifest.json) · [Example placement](study/example.txt) · [Latency versus load](results/latency-vs-load.svg) · [All trials](results/per-run.csv) · [Data guide](study/README.md)

## Serve a recorded or live request

Use two terminals in the repository root. Stop the server with Ctrl+C. The trusted loopback service accepts fictional data and has no calendar connector.

```sh
# Terminal 1
python3 -m infer serve --backend replay --port 18771
```

```sh
# Terminal 2
python3 -m infer ask --port 18771 --fixture 0 --rid first
python3 -m infer ask --port 18771 --fixture 1 --rid second --detail
```

For live operation read [setup, sizing and recovery](docs/operations.md) first. The measured setup used CPython 3.14.7, uv, curl, a CPU build of [llama.cpp at 171527522](https://github.com/ggml-org/llama.cpp/tree/171527522610996f5f0acf12334e185156ca8f44) on PATH and Qwen2.5-0.5B-Instruct Q4_K_M. Setup installs local environments and fetches the 491,400,032-byte model if absent. The preflight checks configuration and host pressure. A live run can take tens of minutes.

```sh
./setup
./reproduce runs/repro-01 --check-only
./reproduce runs/repro-01
```

This repeats the cache probes, context holdout, frozen schedule and report generation. Reuse the same directory after a guard stop once the host is stable. To repeat development selection on a separate run use `./reproduce runs/repro-tuned --retune`. Retuning can change the comparator. The original templates have already been inspected.

To run only the service after setup, use `.venv/bin/python -m infer serve --backend live --policy native` and `.venv/bin/python -m infer ask --session demo --method full --detail` in separate terminals. The [typed client](infer/transport.py) and [protocol](docs/schema.md) distinguish transport success from a correct action.

## Limits and provenance

One shared ARM64 Mac, a small quantized model, a constrained grammar and short synthetic traces limit the conclusion. A second engine was visible at trial boundaries in 100 of 106 trials. Only two distinct long scheduling inputs occurred. An earlier context run stopped on swap growth. The analysis retained complete matched blocks and repeated the incomplete case. [Post-hoc controls](study/controls.jsonl) do not establish why individual answers changed.

The project brief defined the question, comparisons and proposed targets. An AI coding assistant implemented the service, ran the local measurements and prepared the analysis. This is a research engineering benchmark. No independent replication or peer review is claimed.

The timing fixture adapts 128 gaps from the [FreeInference Agentic Trace](https://huggingface.co/datasets/harvardMadsys/freeinference_agentic_trace) by Nixon, Tian, Zheng, Gunawi and Yang under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Gaps were derived from sorted start times, rotated, bounded and rescaled for selected secondary loads. All conversations are fictional. See [source revisions, related work and licences](docs/sources.md) and the [90-second demo](docs/demo.md).
