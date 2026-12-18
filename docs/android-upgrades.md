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
