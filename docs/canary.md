# Canary Receipts: proof after deploy

The CI receipt proves the checks passed. The canary receipt proves the new version is **actually serving traffic** and that its metrics stay within agreed limits. Until there's enough traffic to tell, it says so.

```bash
receipts canary --version $GIT_SHA --watch --config-ref origin/main
```

| State | Meaning | Exit |
|---|---|---|
| ⏳ Deployed, not yet verified | Live, but traffic is below `min_requests`, or the window isn't over yet | 3 |
| ✅ Verified | Serving the new version, enough traffic, every metric within limits for the whole window | 0 |
| ❌ Failed | A metric broke its limit or the old version is still serving: roll back | 1 |

Add a `canary` block to `receipts.contract.json`. Every check is just a command that prints a value, so it works with Prometheus, Datadog, CloudWatch or plain `curl`:

```json
"canary": {
  "min_requests": 500, "window_minutes": 15, "interval_seconds": 60, "fail_after_consecutive": 2,
  "traffic": {"run": "curl -s 'http://prom/api/v1/query?query=...' | jq -r '.data.result[0].value[1]'"},
  "checks": [
    {"name": "serving new version", "run": "curl -s https://api.example.com/version", "expect": "{version}"},
    {"name": "error rate %", "run": "<query>", "max": 1.0},
    {"name": "p95 latency ms", "run": "<query>", "max": 400}
  ]
}
```

- It never says ✅ on too little data. With `fail_after_consecutive: 2` (recommended), a one-minute blip is forgiven but two bad samples in a row fail the canary.
- **Benchmark** (180 simulated deploys): bad deploys promoted, CI-only **100%** → one health check **50%** → Canary **16.7%**, with **0** good deploys wrongly failed. [Details](https://github.com/aichallenge20m-ui/receipts/blob/main/bench/README.md#canary-benchmark-simulated-deploys).
- `--config-ref origin/main` reads the limits from main, so a deploy can't loosen its own thresholds.
- Canary receipts are signed and link back to the commit's CI receipt. Once one is verified, a "deployed to staging" claim in a later receipt turns ✅ instead of ⚠️.
- There's an example workflow in [`examples/canary.yml`](https://github.com/aichallenge20m-ui/receipts/blob/main/examples/canary.yml).

Idea from a LinkedIn commenter, thank you!
