# Check older expense clients before an API change

Run from the checkout root with Python 3.12 or later on Linux.

```sh
python -m scripts.client_matrix --candidate broken  # exits 1
python -m scripts.client_matrix --candidate fixed   # exits 0
```

Each command checks two synthetic client contracts against the known-good
`stable` API and the selected proposal. Each build and API pair gets its own
disposable HTTP server on 127.0.0.1 with the same coffee expense. The revision
names identify variants in the script. The JSON fixtures select the field each
client reads for the price in cents. The runner verifies their SHA-256 digests
against the supported roster before use.

| Build | Workflow | stable | broken | fixed |
| --- | --- | --- | --- | --- |
| 101 | list-expenses | pass | pass | pass |
| 101 | open-expense | pass | missing `amount` | pass |
| 202 | list-expenses | pass | pass | pass |
| 202 | open-expense | pass | pass | pass |

The broken API returns only `total` for the price. The fix restores `amount`
alongside `total` so both clients read 450. Inspect the JSON results for the
build digest, API role and revision, workflow, expected value and observation.

To reproduce incomplete coverage, pass `--fixtures DIR` with only a copy of
`202.json`. All four rows for 101 report `untested` with reason `missing-build`.
Exit 1 means a failed or untested row. Exit 2 means an invalid input or an
incomplete run, including a substituted fixture. Only a complete pass exits 0.

This is synthetic service-only evidence. No mobile binary, device, production
API or saved user history participates in the check.

For executable Android sync logic, see [Linux replay](../offline-expenses/README.md#replay-retained-sync-clients-on-linux).
