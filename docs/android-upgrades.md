# Check APKs before a retained Android upgrade

Use the package ID recorded with the saved history. Pass the baseline APK first,
followed by every build that will run against that history. Put Android SDK
Build Tools on PATH or pass the absolute path to `apksigner`.

```python
from pathlib import Path

from simbox.fabric.apk_upgrade import checked_upgrade_apks

with checked_upgrade_apks(
    Path("old.apk"),
    Path("stable.apk"),
    Path("candidate.apk"),
    package="org.simbox.offlineexpenses",
) as (old, stable, candidate):
    # Only now acquire the test devices and restore the isolated histories.
    # Pass these staged paths to the Android driver inside this block.
    print(old, stable, candidate)
```

The context manager checks each compiled manifest and runs
`apksigner verify --verbose --print-certs`. Every build must have the same
complete set of SHA-256 signing certificate fingerprints. Signer order can
differ. The check raises `FabricError` before entering the block if verification
fails, evidence is missing, or identities differ. Stop the run in that case.
A fresh install would lose the history under test.

The private copies under `SIMBOX_HOME` expire when the block exits. The caller
must supply a trusted baseline and separately verify restored device state.
This check does not attest to the installed app, evaluate signing key rotation
lineages, or guarantee that a device will accept a version change.
Ordinary single-APK installs and disposable probes do not require this preflight.

## Compare upgrades on restored AVDs

Use `run_retained_upgrades` with an Android driver and one exclusively leased,
running AVD per candidate. Restore each AVD from a **copy** of the same old
checkpoint before the call. Keep the original offline. Hold the leases through
the last observation. The runner never boots, resets, seeds or uninstalls an app.

For the offline expenses fixture, build old, stable, broken and fixed with the
same private test key. Supply the digest recorded when saving the old history.
The following adapter expects your harness to provide a read-only probe.

```python
from collections.abc import Callable
from pathlib import Path

from simbox.fabric.android_upgrade import UpgradeState, run_retained_upgrades
from simbox.fabric.drivers.android import AndroidDriver


def compare_expenses(
    driver: AndroidDriver,
    builds: Path,
    saved_digest: str,
    probe: Callable[[str, str], UpgradeState],
) -> dict[str, bool]:
    results = run_retained_upgrades(
        driver,
        builds / "OfflineExpenses-old.apk",
        {
            f"expenses-{variant}": builds / f"OfflineExpenses-{variant}.apk"
            for variant in ("stable", "broken", "fixed")
        },
        package="org.simbox.offlineexpenses",
        history_sha256=saved_digest,
        observe=probe,
    )
    return {result.device: result.preserved for result in results}
```

The probe receives the AVD name and package. Return `UpgradeState` with two
lowercase SHA-256 hex digests. Hash the installed base APK bytes independently
on the selected device. For history, use the same canonical encoding as the
checkpoint, for example sorted records of ID, amount in cents, currency and
pending status, retaining duplicate rows. Exclude the build label. Wait for
migration to finish with a bounded timeout and raise on missing evidence.
The fixture's visible labels alone cannot prove row IDs or pending status.

All APKs pass preflight before the first probe. Every fork must match both
saved digests before the first write. In a multi-AVD run each fork is checked
again just before its replacement install. The driver installs the private
copy with `-r`, launches the package and the probe checks the installed build
and resulting history. Expect stable and fixed to preserve both rows and
broken to lose lunch. Inspect every `preserved` flag. A mismatch allows the
remaining comparisons to run. An observation, install or launch error stops
the run and earlier forks may already have changed. Discard the working copies
and restore fresh forks before retrying. Sync, clean-install controls and
checkpoint creation remain separate experiments.
