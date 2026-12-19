# Decision 001 | Two-slot CPU experiment

These rules apply to the measured workload. The full-history scheduling arm and the context comparison use separate test populations.

## 1. What may the context discard?

**Default.** Use all visible turns for the scheduling experiment. Never execute an action outside the toy board. A short method has to preserve every required action, including a request for clarification, to qualify for automatic use. On overflow refuse the experiment explicitly. Do not truncate a correction to get a timing.

**Choices.** Retain exact history at the cost of longer prefill. Keep a token-bounded digest and risk erasing a field. Keep only recent turns and risk losing an older day. Add a versioned field record at the expense of ordinary summary space and stable cache prefixes. The flat record isolates versioning and presentation together. It cannot restore a discarded version.

**Evidence.** Full history succeeded on 2 of 48 held cases, the ordinary summary on 4, recent turns on 6, the flat record on 7 and the versioned record on 21. All four short methods lost at least one action that full history got right. A correct previous field readback does not ensure that the model applies the final edit. None qualified.

**Revisit if** a separately frozen model, prompt and unseen case set pass the action guard, including cancellations, negation, clarification and private suffixes. An option that asks unnecessarily changes the product contract. Assess its abstention and wrong-write rates separately.

## 2. What makes the competing scheduler fair?

**Default.** Admit the same demand on two permits, with an identical age override, hard queue and decoding limits, context size, prompt hashes, launch settings and memory ceiling. Never give the proposal private state or tomorrow's traffic. Give native automatic placement continuous batching and its prefix cache. Allow each arm the same two RAM choices in development. Keep the exact same RAM profile for the causal zero-weight comparison. Select the strongest eligible competitor before holdout.

**Choices.** FIFO is easy to reason about. Sticky affinity may wait for its own slot. Shortest effective prefill can defer cold jobs. A reuse heuristic with a wait-to-work lane mitigates that. Matching sees both placements but only when both slots are free. A penalty can be useful when a greedy choice destroys a sole copy. It can spend time checking siblings that never become relevant. A soft urgency score alone gives no strict bound.

**Evidence.** Native at 0 MiB additional RAM won the development sweep. The holdout changes 64 placements against the local greedy choice. The rank defining the primary tail is cold on both arms in every block. A simple difference in cache hits cannot settle the latency question.

**Revisit if** incoming traffic shows a different opportunity rate, service-level objective, number of slots or RAM restore behaviour. If the intended application cannot tolerate the three-millisecond gather window, include an ungated native front end as a separate version. The current native control shares the admission wrapper.

## 3. Which trade-off justifies use?

**Default.** Retain native for local investigations. Require human verification of every proposed booking. Decline automatic use. The proposed scheduler fails the engineering target, and model quality prevents unattended action even with a faster backend.

**Choices.** A system optimizing prompt work, median TTFT or token cost might like a different configuration. These are secondary measures here. Dropping errors, changing objectives or relaxing cold limits after looking at the data would give a different experiment.

**Evidence.** The primary reduction was -2.31% with 95% interval [-6.35%, +1.46%]. Goodput and cold point losses were within the proposed limits, but their upper confidence limits exceeded them. Three newly stale outputs veto use, even with one formerly incorrect action repaired. The observed difference is compatible with both signs. Do not claim proven slowdown or a general null across machines.

**Revisit if** a newly preregistered run improves the target load by at least 10%, with strictly positive lower interval limit, guardrails and preserved required semantics. A change in the decision criteria goes into decision 002, a new manifest and a new directory. Keep version 001 and its inputs.
