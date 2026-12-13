# Adaptive evaluation

This project measures the performance layer it adds around LiteLLM without
reimplementing LiteLLM's token, cost, spend, or observability systems.

## Reproduce

Offline, deterministic fixture:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --samples 5
```

With an explicit scenario input rate:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --samples 5 \
  --input-rate-per-million 2
```

Optional live warm-path sample:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --runtime-dir .runtime \
  --live-warm-samples 5
```

The offline run contacts no service. Live mode uses the existing local
LiteLLM endpoint and reads its key from the environment or ignored runtime
`.env`; it never prints or writes the key. It sends a one-token `OK` request
per sample. It does not unload models, stop launchd, or force a cold load.

## Latest sample

**Run date:** 2026-12-13<br>
**Evaluation revision:** pre-release source revision validated before commit<br>
**Hardware:** Apple Silicon arm64 macOS, 16 GiB unified-memory fixture,
Python 3.11.7  
**Configuration:** generated `.runtime/config.yaml`; offline policy probes use the
client-facing `auto` contract and do not call a provider; live samples use the
authenticated local LiteLLM `auto` route.
**Fixture sample size:** 5 deterministic synthetic coding-agent contexts<br>
**Live warm sample size:** optional; not part of this offline aggregate

The default corpus contains a simple question, duplicated tool output, repeated
file context, a long stale conversation, and repeated tool schemas. The
aggregate sums the five fixture inputs before and after the same
`ContextOptimizer` and policy pass.

| Metric | Baseline | Adaptive | Classification |
|---|---:|---:|---|
| Input characters | 63,048 | 25,028 | Measured aggregate |
| Estimated input tokens | 16,026 | 6,346 | Estimated with `ceil(chars / 4)` |
| Input characters removed | — | 38,020 / 60.30% | Measured aggregate |
| Estimated tokens removed | — | 9,680 / 60.40% | Estimated from characters |
| Duplicate messages removed | 1 | 0 | Measured aggregate |
| Duplicate tool entries removed | 4 | 0 | Measured aggregate |
| Tool-schema characters | 1,044 | 348 | Measured, 66.67% reduction |
| Compacted samples | 0 | 1 of 5 | Measured policy decision |
| Projected cost at `$2 / 1M` input tokens | — | `$0.019360` | User-supplied scenario rate |

The exact offline fixture is defined in
[`scripts/evaluate-adaptive.py`](../scripts/evaluate-adaptive.py): it contains
the five deterministic scenarios above. The live request is
`Reply with exactly: OK`, limited to one output token per sample.

The original repetitive stress fixture remains a historical single-fixture
reference: **98.06% fewer estimated input tokens** (9,738 → 189),
**98.49% fewer context characters** (38,601 → 581), one duplicate tool message
removed, and a 115.17 ms warm median across `n=5`. It is intentionally not
treated as representative of the aggregate corpus.

The route names in this table are current configuration examples, not fixed
model requirements. Bring-your-own Ollama or Hugging Face models can replace
them through the local runtime catalog.

## Controlled cold-vs-warm sample

The adaptive evaluator also supports an explicit local cold-start check. It
unloads only the named Ollama model with `keep_alive=0`, verifies that Ollama's
`/api/ps` no longer reports it, then measures the next authenticated LiteLLM
request and subsequent warm requests. It does not stop launchd services,
restart LiteLLM, or unload any other model.

**Run date:** 2026-12-13<br>
**Hardware:** Apple Silicon arm64 macOS 14.6, 16 GiB unified memory<br>
**Model:** client-facing `auto`, resolving to `qwen2.5-coder:3b` locally<br>
**Configured context:** 12,288 tokens<br>
**Keep-alive:** `30m`<br>
**Samples:** cold `n=2`; warm `n=5`<br>
**Classification:** measured repeated local run, not a universal benchmark

| Phase | Result |
|---|---:|
| Cold requests after controlled unload | 1,107.04–1,114.91 ms; 1,110.97 ms median, p95 1,114.91 ms |
| Warm requests | 139.90–182.46 ms; 162.91 ms median, mean 162.72 ms, p95 182.46 ms |
| Residency after samples | model resident |

A separate one-sample prewarm-impact sequence unloaded the same named model,
sent an explicit prewarm request, and measured the next request: prewarm
request **747.13 ms**, follow-up **120.43 ms**. This is a one-sample
comparison, not a stable latency estimate.

Reproduce the sample from a checkout with the managed services available:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --runtime-dir .runtime \
  --live-model auto \
  --live-ollama-model qwen2.5-coder:3b \
  --live-cold-samples 2 \
  --live-warm-samples 5 \
  --live-context-tokens 12288 \
  --input-rate-per-million 2
```

Add `--live-prewarm-samples 1` for the separate unload → prewarm → follow-up
comparison.

Prewarming reduces avoidable cold starts when the next model is predictable,
but it cannot eliminate load time when a different model must be loaded or
memory pressure forces the resident model out. The cold result is especially
sensitive to model size, quantization, disk/cache state, concurrent workload,
context configuration, and provider routing.

## Cost interpretation

No actual provider rate is assumed by the project. With a user-supplied
scenario rate of `$2 / 1,000,000` input tokens:

```text
9,680 estimated tokens / 1,000,000 × $2 = $0.019360 projected
```

This is a **projected scenario**, not a bill, not a LiteLLM spend record, and
not a claim that every conversation saves the same amount. Output tokens,
cache pricing, provider minimums, and cloud routing are intentionally outside
this calculation. The historical single-fixture value was `$0.019098` at the
same hypothetical rate.

## Latency interpretation and limitations

The live samples measured the existing authenticated LiteLLM path after the
managed services were already running. The repeated cold run unloads only the
named Ollama model; the prewarm comparison is intentionally only one sample.
These are not a baseline versus adaptive provider latency delta, because both
paths use the same LiteLLM/Ollama services.

The fixture's large reduction is expected because it deliberately repeats
stale output. Real savings depend on client serialization, repository size,
tool-output repetition, model tokenizer behavior, context limits, and policy
configuration. LiteLLM remains authoritative for exact tokenization, provider
latency, usage, and cost.
