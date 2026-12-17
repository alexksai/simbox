# Offline expenses Android fixture

This fixture is a small, fully offline APK used for Android artifact and retry tests. It keeps the package name `org.simbox.offlineexpenses` across the `old`, `stable`, `broken`, and `fixed` variants. Clean installs seed two expenses. An upgrade from the `old` variant to `broken` intentionally drops lunch, while a clean `broken` install remains complete. Successful sync retains local history. The variants are intentionally simple so tests can compare package identity and signing compatibility without Apple downloads or a device.

Build one or all variants with the local Android SDK.

```sh
ANDROID_HOME="$ANDROID_HOME" ./build.sh fixed
for v in old stable broken fixed; do ./build.sh "$v"; done
```

APKs and the private test keystore are stored below `SIMBOX_HOME/offline-expenses` and are never written to the repository. The keystore is generated once and reused, which makes signatures compatible across variants while keeping credentials out of git.

Run one disposable sync service in a separate shell. It binds to loopback, prints its selected port, and accepts JSON `POST /expenses`. Retrying an identical payload succeeds without adding a duplicate (HTTP 200). Reusing an ID with a different payload returns HTTP 409. `GET /expenses` returns the canonical list. Use a unique instance for each run when multiple runs share a host.

```sh
python3 service.py --port 0
```

The service prints the selected port. Forward that port to an Android emulator with ADB, then set the fixture's loopback endpoint to the forwarded port when exercising a device.

```sh
adb reverse tcp:8765 tcp:<actual-port>
# Keep the service running on its printed port.
```

Use a unique `--instance` for each run. When `--data-dir` is omitted, state is rooted under `$SIMBOX_HOME/offline-expenses` and each default invocation receives a private run directory. Stop the one service after the run and remove its instance directory during teardown.

Only a missing `expenses.json` starts a new history. If the file is unreadable or invalid, the service refuses to start. If it changes unexpectedly during a run, updates are rejected. Stop the service, restore a valid copy or correct its permissions, then restart with the same instance. Never share one instance between writers.
