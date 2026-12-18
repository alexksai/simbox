# Compare offline expenses on Linux

Run two disposable sync services with distinct storage directories and loopback ports.
Use the Android offline-expenses fixture from [PR #124](https://github.com/anshpay/simbox/pull/124)
or a compatible service. The comparison needs only Python 3.12+ and reads each
service once with `GET /expenses`. Pause writes while it runs. Different ports
alone cannot prove storage isolation.

After reconnecting each client, run the first command. Retry sync on both clients
and run the second command. The step labels describe actions you have already taken.

```bash
python scripts/compare_expenses.py --baseline 8765 --candidate 8766 --step reconnect
python scripts/compare_expenses.py --baseline 8765 --candidate 8766 --step retry
```

Both services must return a JSON array with a Content-Length of at most 64 KiB.
Each row needs a string `id`, a positive numeric `amount` and `currency` set to
`EUR`. The checkpoint expects exactly one `e-coffee` (€4.50) and one `e-lunch`
(€12.00). Both histories are checked independently so a shared loss fails.
The first difference follows baseline then candidate, coffee then lunch, then
unexpected IDs in lexical order. Response order and descriptions are ignored.

Exit 0 means both histories passed. Exit 1 means a mismatch. For example, a
candidate missing lunch produces this `first_difference` in the JSON report.

```json
{"service":"candidate","id":"e-lunch","reason":"missing","expected_count":1,"observed_count":0}
```

Exit 2 means invalid arguments or unavailable or malformed evidence. The result
covers server state only. It cannot establish device contents, upgrade behavior
or which client wrote a row.
