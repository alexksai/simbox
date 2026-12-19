# Run the expenses handoff over verified loopback TLS

The [executable operator example](../../tests/test_expense_mesh_tls.py) starts
with an empty broker and no paired node. Run from this checkout on Linux with
Python 3.12+, pytest, OpenSSL with `req -addext`, uv and cached build tools.
This uses synthetic inventory, one trusted UID and separate directories and
processes on one machine. It requires no device or public listener.

```bash
(
  set -eu
  umask 077
  work=$(mktemp -d)
  trap 'rm -rf -- "$work"' EXIT
  command -v openssl
  uv build --offline --wheel -o "$work"
  uv venv --offline --python "$(command -v python)" --system-site-packages "$work/env"
  uv pip install --offline --python "$work/env/bin/python" "$work"/*.whl
  PYTHONPATH=$(python -m site --user-site) "$work/env/bin/python" -m pytest \
    -o pythonpath= --basetemp="$work/run" -q -rs tests/test_expense_mesh_tls.py
)
```

Require **two passes**. A skip gives no TLS evidence. The runner uses local
test dependencies. The producer and worker run the installed wheel with
`python -I`. The fixture generates a one-day key pair in a private temporary
directory, wraps the loopback server socket before serving, and scopes
`SSL_CERT_FILE` to the trusted exchanges. It checks rejection with no trust
and with a trusted certificate for the wrong address.

## Operator and worker inputs

1. Provision each private directory with its own version, inventory and
   approved archive digest as in [scoped handoff](scoped-handoff.md).
   The fixture writes the synthetic digest to both directories before pairing.
   In use, independently verify these pins and the origin on each side.
   Never derive approval, credentials or trust roots from transferred data.
2. The example creates a dedicated local server on an ephemeral IPv4 loopback
   port. It calls `server.mesh.issue_join_code(node_id="demo-linux")` and
   consumes that code once with `server.mesh.pair` and a synthetic Linux
   manifest. The operator keeps the broker and private Unix socket local.
3. For this listener the operator approves exactly
   `f"https://127.0.0.1:{server.server_port}"`. Pass that trusted string as
   `approved_https_origin` to `approve_checkpoint(broker, origin, node, key, ...)`.
   The requested origin must match byte for byte. Omission permits only
   canonical `http://127.0.0.1:PORT`. Setting a pin disables HTTP.
4. Write only the dedicated worker bundle to the worker's private
   `worker.json` (0600). Supply the approved origin, operation ID, request
   digest and bundle digest separately. Keep keys, bundle and grants out of
   logs, arguments and messages. The example queues fork and cleanup through
   the local socket and runs the opted-in worker once per authorized phase.
5. Confirm cleanup removed the operation's expenses directory before revoking
   the grant and node. Retire the bundle, close the socket and stop the
   server. The command discards disposable fixture data on exit. For an
   uncertain real operation retain both journals for local reconciliation.
