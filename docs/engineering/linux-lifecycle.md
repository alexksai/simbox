# Linux x86sim lifecycle integration test

Ordinary pytest runs only the fake orchestration in `tests/test_linux_lifecycle.py`.
It supplies no live evidence. The manual test requires an approved, exclusive,
disposable Linux host and a non-root account. Never point it at a developer home.

Prepare a clean environment with a private mode-0700 absolute `HOME` named
`simbox-lifecycle-<run>`, private temporary and XDG directories, and no inherited
engine overrides. Use disposable writable runtime and cache overlays. Set
`X86SIM_ROOT=$HOME/.local/share/x86sim`, `SIMBOX_X86SIM_BIN=$X86SIM_ROOT/cli/x86sim`,
`X86SIM_SCRATCH=$HOME/cache` (existing) and `SIMBOX_HOME=$HOME/state` (absent).
Provision exactly one installed stopped device named `simbox-lifecycle` with
a known UUID in its folder's `sim.env` under the engine root. Supply the absolute
folder and UUID from provisioning. The test creates no devices and performs no resets.

The host must guarantee a writable exclusive cgroup v2 scope per boot, separate
from the runner. Exclude concurrent writers throughout, since stop uses a name.
Paths alone cannot prove mount isolation or exclusive ownership. Without these
guarantees leave live verification blocked. Run from the reviewed checkout
with its Python environment and an external job deadline allowing for cleanup.

```sh
PYTHONPATH=src python tests/linux_lifecycle.py --exclusive-disposable-host \
  --home "$HOME" --device-folder "$DISPOSABLE_FOLDER" --uuid "$DISPOSABLE_UUID"
```

After Home, the runner requests a freeze, writes `0` to the freezer and
immediately requests another freeze without polling or sleeping. The first
thaw result acknowledges the write only. The kernel may remain frozen across
that pair. After the second thaw the runner requires a populated `frozen 0`
observation. It then runs two separate cycles, each requiring populated
`frozen 1` followed by populated `frozen 0` in `cgroup.events`. It checks Home,
stops, immediately reboots and stops again.

Preflight captures the control path and the opened directory’s device and
inode. Every freeze, thaw and unlink-error refreeze uses that identity.
Keep manager exclusivity through cleanup. Membership checks cannot prevent
concurrent migration. Strict thaw and refreeze require the recorded process
owners and start times, exact membership and no child groups. An uncertain
freeze can leave a UUID-bound recovery record. Cleanup uses the same checks
before releasing that scope. A missing or changed scope leaves the record
for investigation. Do not redirect recovery to a replacement scope.
If inventory, identity or recovery is uncertain, quarantine the host and inspect
it before disposal. The runner leaves the private files for inspection.

Keep UTC, exact source SHA, engine digest, runtime, host, timings, exit status
and cleanup outcome together privately. Only a successful manual run counts
as Linux-emulated lifecycle evidence. It tests neither UI nor Apple hardware.

Use a device-named leaf such as `x86sim-simbox-lifecycle.scope`. A numeric
scope can support UUID discovery but fails freezer naming before membership
is checked. Even in a correctly named leaf, a supervisor such as an unverified
`timeout` process blocks freezing. Keep supervisors outside from launch.
Never move processes to satisfy this check.

The runner passes `exclusive_cgroup=True, require_cgroup=True` to
`freeze_device`. Exclusivity alone still permits the normal signal fallback.
Preflight and fresh lookups report refusal categories without printing
process IDs or paths. A successful preflight cannot guarantee a later freeze.
