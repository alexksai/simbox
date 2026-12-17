# Offline expenses Android fixture

This fixture is a small, fully offline APK used for Android artifact and retry tests. It keeps the package name `org.simbox.offlineexpenses` across the `old`, `stable`, `broken`, and `fixed` variants. Clean installs seed two expenses. An upgrade from the `old` variant to `broken` intentionally drops lunch, while a clean `broken` install remains complete. Successful sync retains local history. The variants are intentionally simple so tests can compare package identity and signing compatibility without Apple downloads or a device.

Build one or all variants with the local Android SDK.

```sh
ANDROID_HOME="$ANDROID_HOME" ./build.sh fixed
for v in old stable broken fixed; do ./build.sh "$v"; done
```

APKs and the private test keystore are stored below `SIMBOX_HOME/offline-expenses` and are never written to the repository. The keystore is generated once and reused, which makes signatures compatible across variants while keeping credentials out of git.

Run the disposable sync service in a separate shell. It binds to loopback, prints its selected port, accepts JSON `POST /expenses`, and treats repeated expense IDs as successful no-ops. `GET /expenses` returns the canonical list. Each fork or test should start its own process and port.

```sh
python3 service.py --port 0
```

The service prints the selected port. Forward that port to an Android emulator with ADB, then set the fixture's loopback endpoint to the forwarded port when exercising a device.

```sh
adb reverse tcp:8765 tcp:<actual-port>
python3 service.py --port <actual-port> --instance run-1
```

Use a unique `--instance` for each run. The service removes its temporary state directory when the run is complete. When `--data-dir` is omitted, state is rooted under `$SIMBOX_HOME/offline-expenses` and each default invocation receives a private run directory. Stop the service and remove that run directory during teardown.
