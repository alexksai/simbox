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
concurrent migration. Freeze and recovery refreeze require exact membership.
A recovery flag or active thaw intent also requires the full recorded set.

After the second inventory check, pinned freeze refreshes process membership
once from procfs. At least one original PID with the same start time must
match the UUID directly at both checks. A generation-checked PS binding
counts. A scope-only helper cannot establish continuity. Verified joins and exits
confirmed by `ESRCH` are allowed. If the independent probe still reports a
missing original PID as live, the refresh requires two strict observations
of its original start time, real UID and single-thread zombie state around
an exact unified path check against the pinned leaf. The zombie must be
absent from `cgroup.procs`. The final new-freeze callback rejects any target
that has become a zombie. Uncertain exits or complete replacement abort
before the write, even with the same UUID and pin. The refresh cannot prevent
later forks or migration, so keep other managers excluded through cleanup.

For normal pinned thaw only, the runner can release a childless scope when
`cgroup.procs` lists exactly the nonempty set of remaining live members.
Every omitted PID must still be readable as an unreaped zombie (state `Z`,
one thread). A listed zombie or a leader with surviving threads blocks thaw.
For every recorded PID, the runner checks real UID, start time and state
around an exact match of the unified cgroup path. On hybrid hosts, valid v1
rows may contain `..` relative to a cgroup namespace root. Only the single
unified path is used for discovery and thaw. The runner repeats these checks
after reading membership. Missing, reaped, moved or ambiguous identities
block the write. A successful thaw retires the full record. The immediate
refreeze discovers its own targets. No check here establishes why a prior
kernel event changed.

Before reporting success, a pinned freeze checks the full set of process
identities and the group's membership again. A mismatch triggers rollback.

Pinned records carry a `pinned_cgroup` marker, including when a write has an
uncertain outcome. Ordinary thaw refuses these records before writing a thaw
intent. Recovery requires the original pin, device UUID and matching record.
Keep the same Simbox build through cleanup. Older versions may ignore the
marker, and records without it retain legacy behavior. Never remove the
marker or redirect recovery to a replacement scope.

Cleanup uses the same pinned thaw rules. If the scope is missing or changed
during pinned thaw, preserve the record for investigation.
Before cleanup stops an active first boot with a pinned scope, it requires
populated `frozen 0` on that same scope, even if no freeze record remains.
Failure blocks stop. After verified shutdown and an idle check, the runner
discards the first pin before reboot. It makes no freezer writes on that boot.

If both unlink and in-place clearing fail after thaw, pinned refreeze checks
the original directory, exact membership, process paths, UIDs and start times
again after observing `frozen 1`. Only a verified match permits clearing the
new thaw intent. On verification failure, rollback requests `0` through the
original open control, even if a late member joined. It never migrates tasks
or writes to a replacement. The record and intent remain. A rollback write
does not confirm thaw. Quarantine the host and inspect the original scope
before recovery if its state or ownership is uncertain.

Automatic rollback after a failed freeze is an exception. It can release late
members of the original scope without rechecking membership or child groups.
It checks the recorded directory identity and never targets a replacement.
If rollback leaves cleanup uncertain, quarantine the host. Likewise, if
inventory, identity or recovery is uncertain, quarantine the host and inspect
it before disposal. The runner reports the failing lifecycle stage and any
cleanup failure separately. Preserve the private files for inspection.
A surviving record alone cannot prove that the scope remains frozen.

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
