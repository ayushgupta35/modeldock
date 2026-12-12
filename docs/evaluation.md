# Adaptive evaluation

This project measures the performance layer it adds around LiteLLM without
reimplementing LiteLLM's token, cost, spend, or observability systems.

## Reproduce

Offline, deterministic fixture:

```bash
python3 scripts/evaluate-adaptive.py --config .runtime/config.yaml
```

With an explicit scenario input rate:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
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

**Run date:** 2026-12-12  
**Evaluation commit:** `ac6f8a8ba5336f306e7abacf62bcc4a5b408e089`  
**Hardware:** Apple Silicon arm64 macOS, 16 GiB unified-memory fixture,
Python 3.11.7  
**Configuration:** generated `.runtime/config.yaml`; offline policy probes use the
client-facing `auto` contract and do not call a provider; live samples use the
authenticated local LiteLLM `auto` route.
**Fixture sample size:** 1 synthetic coding-agent context  
**Live warm sample size:** 5 authenticated local requests

The fixture intentionally contains stale repository scan output, one duplicate
tool output, two identical tool-schema entries, a preserved decision, and a
current code-change request. It is a stress case for context compaction, not a
representative average conversation.

| Metric | Baseline | Adaptive | Classification |
|---|---:|---:|---|
| Input characters | 38,601 | 581 | Measured fixture result |
| Estimated input tokens | 9,738 | 189 | Estimated with `ceil(chars / 4)` |
| Input characters removed | — | 38,020 / 98.49% | Measured fixture result |
| Estimated tokens removed | — | 9,549 / 98.06% | Estimated from characters |
| Duplicate tool messages | 1 duplicate | 0 duplicates | Measured |
| Tool-schema characters | 348 | 174 | Measured, 50% reduction |
| Compaction | no | yes | Measured policy decision |
| Normal-memory route | `auto` | `auto` | Measured policy decision |
| Critical-memory, cloud opt-in | local/default | `Amazon Ergo` example | Measured policy decision |
| Critical-memory, local privacy | local/default | `Qwen 2.5 Coder 3B` example | Measured policy decision |
| Warm request latency | — | 91.05–5,539.77 ms, median 115.17 ms | Measured, `n=5` |

The exact offline fixture is defined in
[`scripts/evaluate-adaptive.py`](../scripts/evaluate-adaptive.py): it contains
one system instruction, a deliberately repeated stale repository scan, two
identical tool outputs, a preserved decision, a current code-change request,
and two identical tool schemas. The live request is
`Reply with exactly: OK`, limited to one output token per sample.

The route names in this table are current configuration examples, not fixed
model requirements. Bring-your-own Ollama or Hugging Face models can replace
them through the local runtime catalog.

## Controlled cold-vs-warm sample

The adaptive evaluator also supports an explicit local cold-start check. It
unloads only the named Ollama model with `keep_alive=0`, verifies that Ollama's
`/api/ps` no longer reports it, then measures the next authenticated LiteLLM
request and subsequent warm requests. It does not stop launchd services,
restart LiteLLM, or unload any other model.

**Run date:** 2026-12-12<br>
**Hardware:** Apple Silicon arm64 macOS 14.6, 16 GiB unified memory<br>
**Model:** client-facing `auto`, resolving to `qwen2.5-coder:3b` locally<br>
**Configured context:** 12,288 tokens<br>
**Keep-alive:** `30m`<br>
**Samples:** cold `n=1`; warm `n=5`<br>
**Classification:** measured local run, not a universal benchmark

| Phase | Result |
|---|---:|
| Cold request after controlled unload | 1,090.30 ms |
| Warm requests | 153.69–286.94 ms; 258.25 ms median |
| Residency after samples | model resident |

Reproduce the sample from a checkout with the managed services available:

```bash
python3 scripts/evaluate-adaptive.py \
  --config .runtime/config.yaml \
  --runtime-dir .runtime \
  --live-model auto \
  --live-ollama-model qwen2.5-coder:3b \
  --live-cold-samples 1 \
  --live-warm-samples 5 \
  --live-context-tokens 12288 \
  --input-rate-per-million 2
```

Prewarming reduces avoidable cold starts when the next model is predictable,
but it cannot eliminate load time when a different model must be loaded or
memory pressure forces the resident model out. The cold result is especially
sensitive to model size, quantization, disk/cache state, concurrent workload,
context configuration, and provider routing.

## Cost interpretation

No actual provider rate is assumed by the project. With a user-supplied
scenario rate of `$2 / 1,000,000` input tokens:

```text
9,549 estimated tokens / 1,000,000 × $2 = $0.019098 projected
```

This is a **projected scenario**, not a bill, not a LiteLLM spend record, and
not a claim that every conversation saves the same amount. Output tokens,
cache pricing, provider minimums, and cloud routing are intentionally outside
this calculation.

## Latency interpretation and limitations

The live sample measured the existing warm authenticated LiteLLM path after
the managed services were already running. It did not measure a baseline
versus adaptive provider latency delta, because both paths use the same
LiteLLM/Ollama services and a clean comparison would require controlled model
unload/reload experiments. The evaluator therefore reports warm latency and
explicitly leaves cold latency `null`.

The fixture's large reduction is expected because it deliberately repeats
stale output. Real savings depend on client serialization, repository size,
tool-output repetition, model tokenizer behavior, context limits, and policy
configuration. LiteLLM remains authoritative for exact tokenization, provider
latency, usage, and cost.
