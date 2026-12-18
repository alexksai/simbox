# Apple expense retention fixture

This disposable iOS fixture exercises seeded expense data across a rebuild and
upgrade. The `stable`, `broken`, and `fixed` revisions are deliberately kept
as separate source revisions. The broken revision drops the lunch record,
while the fixed revision retains both records and their pending state.

The project is intentionally small and contains no Apple SDK, signing assets,
or generated products. Build it only on an authorised Mac with Xcode and an
iOS 27.2 simulator. `SimboxProbe` remains a separate project and is not used
as evidence for data retention.

## Offline rehearsal

```sh
python3 examples/apple-expenses/preflight.py --runtime 27.2
python3 examples/apple-expenses/runner.py --offline --output "$SIMBOX_HOME/apple-expenses-receipts"
```

The preflight is read-only. The runner's offline mode validates the fixture
contract without claiming simulator execution. Live mode requires explicit
`--consent`, a disposable simulator, an exact runtime match, and an isolated
loopback service. Private receipts are written below `SIMBOX_HOME` with mode
0600. They contain hashes and counts only. Raw logs, credentials, device IDs,
and signing material are never collected.

The live checklist is stable seed, stable launch, capture state, upgrade to
broken and fixed from equivalent copies, assert IDs and amounts, reconnect,
retry the same payload, then stop and remove only resources created by the
runner. Runtime 27.3 is a mismatch even when the simulator otherwise boots.

Credit to Vibhuti for the authorised Mac test time. A prior single native run
did not prove restoration, so this fixture treats restoration and retry as
independent assertions.
