# Load tests (gap E11)

`money-paths.k6.js` drives the money paths that matter at launch: wallet reads, P2P transfers (with an
idempotency replay check on every transfer) and the public pay page.

Run it **against staging only** with test accounts — never production:

```
BASE=https://staging-api.bukkapay.com TOKEN_A=<bearer> CARD_A=<wallet id> TOKEN_B_ID=<user id> PIN=<pin> \
  LINK_ID=<payment link id> k6 run money-paths.k6.js
```

Pass criteria (thresholds in the script): reads p95 < 400 ms with < 1% errors; transfers p95 < 800 ms; every
retried transfer replays instead of paying twice. After a run, check the ledger: `python
backend/scripts/check_ledger_invariants.py` must report no imbalance.
