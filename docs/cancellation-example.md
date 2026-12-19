# Reproduce a stale driver after a cancellation

Run the example with a testing wheel that includes this module on Linux. It uses a disposable HTTP service on loopback, three synthetic clients and an invented order for 1,850 cents. No payment provider or device is involved.

```bash
python -m simbox.examples.cancellation
```

The command writes one JSON report. Exit 0 means it reproduced the known driver failure and verified the repair. Exit 1 means the comparison differed from that expectation. Exit 2 means the run was incomplete or the refund could not be confirmed.

| Field | Broken driver | Fixed driver |
| --- | --- | --- |
| `status` | `fail` | `pass` |
| `clients.driver.status` | `assigned` | `cancelled` |
| `clients.driver.refund_cents` | 0 | 1850 |
| `refund_posts` | 1 | 1 |
| `first_difference` | Driver status | `null` |

Both branches start from one digest-pinned `.simstate` archive. Each writable fork has its own accounts, persisted client views, message queues, backend ledger and logical clock. Compare the two `checkpoint_sha256` values and follow the numbered `timeline` in each branch.

1. The driver goes offline. The customer records the pending operation before sending it.
2. The backend cancels order 42, records one refund and queues an update for each account. It closes the connection before replying.
3. A fresh service instance loads the same files. The customer looks up `refund-42` and requires exactly one matching order, operation and amount before clearing the pending entry.
4. The customer and restaurant sync. On reconnect the broken driver advances its cursor past the unread update. The fixed driver reads from its saved cursor. Both branches use the same assertion for all clients and the backend.

To see how uncertainty stops the comparison, run the following command and expect exit 2.

```bash
python -m simbox.examples.cancellation --unavailable
```

The lookup returns HTTP 503. Both branches report `uncertain` and issue no second refund. The test harness can inspect the ledger directly, but the customer must confirm the outcome through its own read-only lookup.

Client instances and the restarted service run in one Python process. Offline status is simulated. The example removes its temporary forks under `SIMBOX_HOME` on exit. Save stdout to keep a report. Separate machines, installed mobile apps and independent browser access still require live verification.
