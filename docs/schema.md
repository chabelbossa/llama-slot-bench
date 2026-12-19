# Local protocol and evidence schema, version 1

All protocol examples are synthetic. One client writes one JSON object and newline to a TCP connection on `127.0.0.1`. Leave the write side open while receiving. A disconnect signals cancellation. The server emits zero or more JSON Lines events and exactly one terminal status on a connected healthy transport, then closes the connection. Do not expose this trusted lab service to a network or shared untrusted users.

## Input contracts

```json
{"rid":"example.1","session":"case-a","turns":["Workshop A: book Tue in R2.","Move A to Thu.","Change only A's room to R5."],"focus":"A","method":"full"}
```

For benchmark use send `{"rid":"demo","session":"case-a","ids":[151644,8948,198],"limit":12}` with a **complete** rendered token array. These three IDs illustrate the schema only. A runnable payload is `fixtures/booking.json[0].request`. Supported methods are full, summary, recent, ledger and flat. A live text request renders on the server before enqueue. The scheduling test bypasses rendering by design. Request and session IDs are 1 to 64 safe ASCII characters. Session is an affinity hint. Every turn history is self-contained. No previous client's text is appended. No client can pick a slot, inject an answer, declare age or send a future arrival time.

Short methods reserve the literal prefix `Reference ` (with a trailing space) for generated neutral notes. When such a final turn exceeds the input allowance, the builder can omit it and report `neutral_omitted`. Never put a correction inside a reference note. Use `full` for free-form manual input.

The 32 KiB input bound, 32 text turns, 1,024 positions per slot and 12-token decode ceiling are independent. The benchmark always reserves 12. No context shift. Repeated request IDs are rejected while active and across the last 4,096 retained terminal IDs in a running service. This is not a durable idempotency store. There is no automatic retry on an ambiguous disconnect.

| Frame or record | Contract |
|---|---|
| `event` | `rid, kind, text, ids, generated, backend_ns`. Kinds distinguish visible, empty and, for adapters that expose them, reasoning pieces. A header or empty piece cannot be TTFT. |
| `end` | `rid, status, enqueue_ns, dispatch_ns, server_finish_ns, slot_request, permit, backend, alternatives, joint_totals, assignment_ns, cancelled` when applicable. A malformed pre-admission request need not have a validated rid. |
| Status | ok, empty, malformed, overload, duplicate, queue_timeout, timeout, disconnect, cancelled, shutdown, engine_error, client_timeout or transport_error. Disconnect is logged locally if detected by the service. |
| `backend` | Final reported slot and raw timings. In this build `timings.cache_n + timings.prompt_n` equals input length. `tokens_cached` can include generated state. Never substitute it for a hit count. Replay replies have no live counters. |
| `alternatives` | Per idle slot arrays of slot, immediate estimate in ms, unweighted loss in ms, threatened request ID, total score in ms. The ablation computes the loss but gives it zero weight. A zero in the native immediate cost field means delegated, not a timing. |
| `joint_totals` | Oldest two requests in order. Total costs for increasing slot order and its reversal. The first job carries the shared assignment duration. |
| `received.jsonl` | One client receipt at completion, with intended `scheduled_ns`, connection start, actual write `send_ns`, earliest nonempty generated token `first_ns`, separate text and reasoning times, terminal `finish_ns`, all frames and receive times. |
| `arrivals.jsonl` | The same receipts in trace order, plus input hash, input length, predeclared cold tag and hidden evaluation. Only the evaluator has the synthetic truth. |
| `traces/<seed>.json` | Generator split, shape, prompts, request bodies, per-request hashes, chronological offset in ns, planned exposure, oracle, cohort and one whole-trace digest. Request numbering is local to a replay. |
| `contexts.jsonl` | Prior and final model calls with rendering, extraction, tokenizer calls, actual IDs, lost overlap, timings, predictions and verdict. Three cold controls per case are separate observations. |
| `metrics.json` | Per-trial quantities in ms unless the name indicates seconds, tokens, a fraction, count or MiB. Nearest rank. Missing timing fields are null. Samples at both ends include thermal and battery checks. |

## Time origin and verdicts

All nanosecond clocks share a single machine's `time.monotonic_ns` origin. Subtract within a run. UTC stamps order runs only. Server send is followed by client receipt. `first_ns` is delivery of a complete token-bearing frame to this consumer, not time inside the silicon. Qwen here does not expose an independent reasoning channel. A fictitious reasoning piece exercises the transport test only. With a backend that exposes text but no generated IDs, use `first_text_ns` as a labelled proxy. This experiment rejects missing token evidence.

`TTFT = first - scheduled = (send - scheduled) + (first - send)`. Queue time is dispatch minus service enqueue. End-to-end time is terminal receipt minus scheduled arrival. Actual clock values are integers. Output durations divide by 1,000,000 for milliseconds.

A command can update one event, cancel it or explicitly request clarification. The board copy preserves duration, unrelated event and active state. A correct verdict requires the exact action and entire expected state. Flags may overlap. Stale means reusing an obsolete target value or updating a cancelled event. Cross-session match means an answer equals a private twin's distinct target. It is a warning, not proof of leakage. Malformed output, omission, clipping, refusal, missed clarification and unresolved work remain visible. The grammar restricts what failures can appear. This is a small closed action language.
