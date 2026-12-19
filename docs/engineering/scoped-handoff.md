# Scoped synthetic handoff v1

The Python broker owns approval, submission, status and cancellation. An opt-in
worker copies a synthetic counter archive over the existing authenticated
outbound mesh poll connection. This backend has loopback evidence only. It
does not restore a device, run a command, issue a browser session or expose a
new operator HTTP endpoint.

Both peers require the exact original counter archive. Its manifest records
`0.1.5` as part of the v1 fixture, regardless of the installed Simbox version.
The worker checks both the approved SHA-256 and byte equality with its own
counter. A different archive needs a new protocol version. Ordinary state
archives continue to record the installed version.

## Operator and client boundary

Use separate private broker and worker homes. Establish a mesh session first.
Only the local operator may call `MeshBroker.approve_handoff`. Select the
enrolled node, project, target and full lowercase Git SHA from trusted policy.
The SHA records the approved revision. No checkout or build verification occurs.
Use nonsecret identifiers. The broker samples enrollment and lease generation
from its own registry and assigns a fresh operation ID. Each approval allows
one fork and one cleanup. Give each reviewer who needs another copy a separate
approval.

```python
from simbox.fabric.handoff import synthetic_seed

grant = broker.approve_handoff(
    node_id, project_id, target_id, source_rev, synthetic_seed(broker.home), ttl=600
)
request = grant.request
```

Treat the approval result as private. Deliver individual credentials through
a protected channel. Never serialize the whole grant into a response, log
it, put credentials in a reference or URL, or allow a client to call
`approve_handoff` or `inspect_handoff`. A link may identify an operation by
`op_id` only. Resolve it against the signed-in principal's authorized request
and supply the corresponding credential separately. Retain the exact request
across retries. Do not infer a target from browser selection.

| Credential | Broker action | Effect |
| --- | --- | --- |
| view | events | Snapshot and ordered events after a cursor |
| fork | dry_run | Validate without queueing or writing |
| fork | fork | Queue once or return the current snapshot |
| control | cancel | Cancel before dispatch or mark a dispatched fork uncertain |
| control | cleanup | Queue removal once after a terminal fork |
| control | revoke | Fence this approval, including worker access |
| worker | handoff poll | Fetch or acknowledge this operation with the matching mesh key and active session |

The immutable request has exactly `version` (integer 1), `project_id`,
`target_id`, `node_id`, `enrollment_id`, `lease_generation`, `source_rev`,
`artifact_id` (archive SHA-256), `expires_at` (Unix seconds), `op_id` and
`request_digest`. The digest is SHA-256 over sorted compact JSON excluding
itself. The broker compares the whole request with its private durable copy.
TTL accepts integers from 1 to 3600 seconds. Use `MeshOperationError.code`
for refusals such as `project_mismatch`, `target_mismatch`, `digest_mismatch`,
`request_mismatch`, `unavailable_seed`, `permission_denied`, `grant_revoked`
and `invalid_cursor`. Surface refusal without echoing submitted data.

## Local Linux CLI

Keep the existing broker alive. In the operator process, after the approval
above, serve only that request. Choose a short path in a trusted location.
The socket and its immediate directory must be private and owned by the
effective user. Both peers check the Linux peer UID. Processes running under
the same UID share this trust boundary. Use only the operator-supplied path.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from simbox.deploy.private_handoff import serve_private_handoff

with TemporaryDirectory(dir="/tmp") as private:
    endpoint = Path(private) / "handoff.sock"
    with serve_private_handoff(endpoint, broker, request):
        print(endpoint, request["op_id"], flush=True)
        input("Press Enter after the worker acknowledges cleanup. ")
```

In a second terminal under the same account, set `socket` and `op` from
the two printed values. The examples assume the operator has separately
provided each authorized role as a private file containing one line under
`$roles`. A secret manager can also pipe the line directly. Never put the
credential in shell arguments. Each invocation starts a fresh client.

```bash
simbox mesh handoff discover
handoff() {
    local action=$1
    shift
    simbox mesh handoff "$action" --socket "$socket" --op-id "$op" "$@"
}
handoff dry-run < "$roles/fork"
handoff fork < "$roles/fork"
handoff events --after 0 < "$roles/view"
# Run the first worker poll below. Resume from the queued cursor.
handoff events --after 1 < "$roles/view"
handoff cleanup < "$roles/control"
# Run the second worker poll below, then check the final snapshot.
handoff events --after 3 < "$roles/view"
```

To cancel a queued fork instead, run `handoff cancel < "$roles/control"`
before the first poll. Discovery needs no endpoint or credential. It describes
the synthetic counter and the required roles. It does not check whether
a broker or worker is running. A successful fork request can still be queued.
Wait for the worker to report completion before using the copy. Actions
return JSON with `ok` and `result` on success (exit 0), or `ok=false`,
`type`, `error` and a safe `code` on refusal or transport failure (exit 1).
The client allows five seconds for stdin and five seconds for socket I/O.
Frames are limited to 16 KiB. After a timeout, read events for this same
operation before retrying. The client rejects malformed snapshots and
nonconsecutive events with `invalid_response`. Closing the socket preserves
broker state.

## Worker and recovery

```python
from simbox.deploy.mesh_worker import run_handoff_once
from simbox.fabric.mesh_protocol import MESH_PROTOCOL_VERSION

session = dict(
    protocol_version=MESH_PROTOCOL_VERSION,
    session_id=session_id,
    lease_generation=established["lease_generation"],
)
reply = run_handoff_once(worker_home, origin, worker_key, session, request, grant.worker)
# Wait for the client to queue cleanup before the second call.
run_handoff_once(worker_home, origin, worker_key, session, request, grant.worker)
```

Use an existing private worker home and preserve the same session, key, grant
and home across process restarts. Supply the worker credential alone to the
worker. Legacy lease polls never dispatch this work. The worker checks the
received bytes against the digest and its own deterministic v1 fixture.
Different archive encodings fail closed. No user archive, account, queue or
database is imported.

The broker checks the worker grant and request before the worker creates
directories. This preflight neither dispatches work nor returns the seed.
A directory lock under `mesh/handoffs/<project>/<target>/<op_id>/` covers
the second authorization, dispatch and acknowledgement. Each phase journals intent before
its effect and persists the result before upload. Retry the same call after a
transport failure. A completed journal resends its result, an acknowledged
operation returns an idle response with a receipt, and an interrupted or
missing journal on redelivery yields `uncertain`. Inspect before any replacement
approval. Cleanup removes only `fork.simstate` and retains both journal records.
It never overwrites the original outcome.

## Resume and retention

Every client response includes `request`, `state`, `cleanup`, `cursor`,
`revoked`, `gap` and `events`. Start at zero. Each event contains the request,
cursor, phase and state. Deduplicate by operation ID and cursor. Persist the
cursor after applying the response. The last three transitions survive
compaction. For `gap=true` the event array is empty. Replace local state with
the full snapshot in that response and resume after its cursor. Negative,
boolean and future cursors fail.

Fork starts at `approved` and cleanup at `idle`. Each can progress through
`queued` and `dispatched` to `completed`, `failed`, `cancelled` or `uncertain`.
Expiry, node removal and lease replacement fence access on the next broker
operation. The operator can reconcile with `broker.inspect_handoff(request)`.
Schedule cleanup before expiry or revocation. A fenced worker cannot receive
further commands, so any surviving local copy needs operator reconciliation.
Broker receipts and worker journals have no automatic deletion in v1.

Run `pytest -q tests/test_deploy_mesh_server.py -k ScopedHandoff` for the
offline contract. Browser transport, credential distribution and
independent two-host verification remain separate integration work.
