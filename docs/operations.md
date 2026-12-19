# Run, size, inspect and recover

This service is a local research sandbox. It accepts self-contained fictional conversations and produces proposals. It cannot contact a real calendar. Run commands from the project root. Keep ports on `127.0.0.1` and ensure the local account and machine are trusted. No authentication, durable idempotency store, multi-tenant isolation guarantee, public listener or automatic write connector is provided.

## Prepare the environment

| Path | Prerequisites | External access |
|---|---|---|
| `./quick` | POSIX shell, Python 3.11 or later with asyncio. Use `PYTHON=/absolute/path/to/python3.14 ./quick` to override interpreter choice. | None. Internal client and server use loopback. |
| `./audit` | Python 3.11+ and the bundled primary receipts, frozen inputs and result tables. | None |
| Live | CPython 3.14.7, uv 0.11.18 for setup, psutil 7.2.2, curl, matching llama-server and verified 491,400,032-byte GGUF | Setup can fetch public packages and the model. Service uses only local files. |

A clean installation needs a build reporting `llama-server 1.1.0`, build 12774, commit `171527522610996f5f0acf12334e185156ca8f44` and compatible GGML. Use an existing matching binary or build the [pinned source](https://github.com/ggml-org/llama.cpp/tree/171527522610996f5f0acf12334e185156ca8f44) into a private folder. Add its binary directory to that shell's PATH. A new compiler or different libraries are a separate environment. No fresh source build or second machine was validated. Run `llama-server --help` to compare flags. The version check verifies the short revision only.

```sh
umask 077
command -v python3.14 uv llama-server
python3.14 --version
llama-server --version
df -h .
./setup
./reproduce runs/repro-01 --check-only
```

`./setup` operates in `.venv` and `.aux`. The pinned dependency lists are [live](../requirements-live.txt) and [auxiliary](../requirements-aux.txt). Neither pip nor uv needs a global package installation. The downloader resumes `.part` and verifies size and SHA-256 before rename. It never reads a token or uses a hub account. On a mismatch quarantine only your suspect local file outside the expected model name. Inspect its size and digest before intentionally fetching a new copy. No API keys, credentials or unrelated project files are required.

Once setup is complete, use the preflight before each new measurement. The full path defaults to the frozen arm settings and exact precompiled scheduling requests. `--no-pdf` skips the optional renderer. The 128 timing gaps already in [fixtures](../fixtures/gaps.json) suffice. Do not download the full public trace.

## Size the run before starting

The experiment ran on an ARM64 Mac with 18 GiB of physical memory, 12 logical CPUs and existing swap use. Other programs ran throughout. Allow space for the 469 MiB file, environments, package cache and new logs. Avoid using the last available RAM. Low free pages alone are a poor indication of reclaimable memory.

```sh
.venv/bin/python -c 'from infer.host import snapshot; print(snapshot())'
.venv/bin/python -c 'import psutil; print("Available MiB", round(psutil.virtual_memory().available/2**20))'
sysctl vm.swapusage
pmset -g therm
```

The last two commands are for macOS. Check twice for a trend. A second 4 GiB engine was sometimes visible. Do not kill or reconfigure it. Defer the live path if other jobs are stressing the machine. The offline demo and audit remain available.

| Resource | Tested configuration |
|---|---|
| Backend | CPU only, `--device none -ngl 0 --no-repack --no-kv-offload --no-op-offload --fit off`, four compute and batch threads |
| Slots | `-c 2048 -np 2 -cb --no-kv-unified --no-context-shift`. Startup checks both slots at 1,024 each. Reserve 12 decode positions. Reject more than 1,012 prompt tokens at the standard limit. |
| Batch | Batch 256, micro-batch 128, flash attention on. No speculative decoder. Temperature 0, seed 1781, grammar in [llama.py](../infer/llama.py). |
| Cache | K and V f16. Normal slot prefix caching on. `--cache-reuse 0` disables suffix shifting, `--no-cache-idle-slots` keeps idle handling explicit. Native similarity threshold 0.1. Additional RAM cache 0 or 24 MiB. The diagnostic off mode also disables `cache_prompt` per request. |
| Guard | Sampled combined Python process and engine RSS at most 1,024 MiB. Stop on host swap rise above 64 MiB from baseline, pressure level at least 4 on this Mac, a thermal or performance warning, or battery at most 25% off AC. |

The original engine startup log reported 462.96 MiB mapped model buffer, 24 MiB KV, 1.16 MiB output buffer and 9.57 MiB compute buffer. Reconstruct KV by multiplying 24 layers × 2,048 positions × two KV heads × 64 dimensions × two tensors (K and V) × two bytes per element = 25,165,824 bytes. The optional 24 MiB RAM cache is an additional store. Library, tokenizer, allocator and wrapper overhead are real. Use observed peak RSS, not the sum of these four buffers. The held peak was 745.531 MiB.

The guard samples RSS and swap roughly every 200 ms plus boundary snapshots. Thermal readings and detection of other engines occur at boundaries, with extra checks in manual service. A sample can miss a transient peak. It is an abort policy, not OS-enforced isolation. Swap is host-wide. The monitored sum excludes other clients, other workloads and a lightweight parent launcher. No OS settings are modified.

If a periodic counter or its log fails, the monitor stops the owned child and records an interruption. An unresolved `guard-state.json` limits context recovery to whole cases finished before the last confirmed sample. A primary scheduling attempt with this marker cannot qualify or be accepted as complete. Keep the marker and the failed attempt. Restore the missing host counter or writable storage, check preflight, then resume in the same directory. Logs damaged by a storage failure can require a new directory. The guard does not change machine settings.

## Serve and inspect

In one terminal run `.venv/bin/python -m infer serve --backend live --policy native --port 18771`. If occupied, select another free port on both ends. `--port 0` asks the OS to choose a port printed on startup. Use the wrapper port for the client, not the engine's internal port. In a second terminal run the following.

```sh
.venv/bin/python -m infer ask --port 18771 --rid check-01 --session s1 --method full --detail
.venv/bin/python -m infer ask --port 18771 --rid check-02 --session s1 --method ledger --detail
```

A successful transport prints `ok`. Confirm that `slot_request` is -1 in native mode, that the actual slot is 0 or 1, that the prompt fits and that `cache_n + prompt_n` equals `build.n`. The default fictional target is `A Thu R5`. Any other text is a semantic failure. A correct proposal on this example does not remove the human check. Inspect the terminal status even when text has streamed.

The short methods treat a turn beginning with `Reference ` as neutral padding. A long final turn with that prefix can be omitted. Keep edits on their own turns and use `full` for manual free-form examples.

For a typed client on the same port use the following from the project root.

```python
import asyncio
from infer.transport import Client
from infer.visible import TurnLog

log = TurnLog(("Workshop A: book Tue in R2.", "Move A to Thu.",
               "Change only A's room to R5."), "A")
reply = asyncio.run(Client(18771).ask("case-03", "desk", log, "full"))
print(reply["status"], reply["text"], reply["first_ns"])
```

Stop the wrapper with Ctrl+C. It closes the dispatcher and terminates its own child. See `runs/manual/session-*/command.json`, `server.log`, `host.jsonl` and `resource.json` for each manual process. A manual CLI call prints a proposal and optionally metadata. Only benchmark clients persist full request receipts by default. Preserve the exact synthetic input and response before investigating a failure.

## Profile and debug

```sh
mkdir -p .cache
.venv/bin/python -m cProfile -o .cache/demo.prof -m infer demo
.venv/bin/python -c 'import pstats; pstats.Stats(".cache/demo.prof").strip_dirs().sort_stats("cumulative").print_stats("service.py|policy.py|transport.py|replay.py")'
./audit --show r40104.14
.venv/bin/python -m unittest tests.test_service tests.test_policy -v
```

This profile covers the Python replay path. For a manual live profile replace `-m infer demo` with `-m infer serve --backend live --policy native --port 18771`, exercise the wrapper and stop with Ctrl+C. cProfile does not profile native threads inside the child. For actual model work inspect engine prefill and decode counters, [per-run metrics](../results/per-run.csv) and [client receipts](../study/receipts.jsonl). Avoid interpreting instrumentation overhead as a model change.

## Break and recover

| Symptom | Response | Recovery check |
|---|---|---|
| Malformed, oversized or over-budget input | Reject explicitly. Reduce irrelevant text in a new synthetic case or choose an explicit context method. Preserve the latest edit. | A valid request returns exactly one terminal status with a fresh ID. |
| `duplicate` or ambiguous disconnect | Reconcile the prior outcome before resending. A disconnect cancels work if still active. Duplicate tracking is process-local and bounded. | No late frames for a subsequent request. A new ID succeeds after reconciliation. |
| `overload`, `queue_timeout`, `timeout` | Stop increasing load. Retain failures in demand and deadline accounting. Inspect queue, admission, client lag and service time. | Pending queue drains, leases balance, all planned arrivals present. Never silently skip a request. |
| Missing counters, wrong explicit slot, unexpected template | Treat the run as invalid for the cache claim. Check pinned binary, flags, model digest and template. | Repeat the bounded slot probe only after a configuration change or genuine failure. |
| `engine_error`, missing terminal event or lost child | End the wrapper. Do not trust partial text or assume a write occurred. Inspect its own logs. Restart with `native` and a fresh cache. | New call returns `ok` with correct proposed action and a cold first prompt. |
| Pressure guard | Let the guard stop its child. Preserve partial logs. Avoid unrelated processes and OS swap changes. Wait for stable readings. | Review `resource.json` and `journal.jsonl`. Resume the same reproduction path only after preflight succeeds. |
| Valid grammar, wrong action | Block automatic use, preserve visible turns and expected toy state. Check the targeted event, last correction, clarification and unrelated fields. | A timing gain cannot waive an action failure. A new model or prompt needs new held examples. |

The original [recovery drill](../scripts/recover.py) killed only its own deliberately started model child during an in-flight call. That call and the next one returned `engine_error`. The old dispatcher released 2/2 leases. A fresh wrapper and engine returned `A Thu R5` with zero initial hits, followed by successful full and ledger text calls. The new dispatcher released 3/3 leases. The drill has no booking side effects. To repeat deliberately, choose a new unused directory and run `.venv/bin/python -m scripts.recover runs/recovery-02`.

## Roll back and resume

1. Stop admitting new experimental traffic. Let ongoing requests finish or record cancellations. Stop that wrapper with Ctrl+C. Preserve its logs and expected actions.
2. Start `.venv/bin/python -m infer serve --backend live --policy native --port 18771`. Use `--method full` on the client. This restores automatic native slot selection, cached prefixes, common limits and zero additional RAM cache. It cannot resolve the model's semantic failures.
3. Run the fresh-ID check above. If the engine is unavailable or host pressure persists, use `.venv/bin/python -m infer serve --backend replay --port 18771` and `.venv/bin/python -m infer ask --fixture 1 --port 18771`. Label the result as recorded replay.
4. A new full experiment starts with `./reproduce runs/repro-01`. Reuse the exact command and mode to resume. Completed stages are skipped. Accepted scheduling attempts are checked against their recorded receipt hashes. Incomplete context sets retain complete blocks and redo the partial case. Never edit original logs to turn a failure into a completion. An attempt with `complete.json` but no `accepted.json` is checked against its plan, client receipts, action verdicts, guard samples and any recorded metrics. The driver restores the missing marker only if the evidence agrees. Conflicting completed attempts stop the run. If a guard interrupts a primary scheduling arm, that comparison cannot qualify even after a successful retry. An empty context segment contributes no rows. If the final block was recorded before a teardown guard fired, the next run validates method order and seals those blocks without launching another context engine. A changed measured core requires a separate version of the study.

The measured setup and tests are local. Production availability, distributed correctness, security in a hostile environment and capacity beyond the measured two slots remain outside the evidence.
