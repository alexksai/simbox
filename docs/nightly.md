# Opt in to a nightly wheel

Use a reviewed **testing** commit with passing checks and independent sign-off.
Each prerelease keeps its own `nightly-<full SHA>` tag, wheel and SHA256SUMS.
The wheel uses the next patch's development version, commit timestamp and full
Git SHA. Select the exact file even if two commits share a timestamp.
There is no PyPI upload, stable tag, latest release or container change.

## Install and roll back

Copy the full SHA from the reviewed build. On Linux with Python 3.12+ and
authenticated GitHub CLI, run the following in a new shell. Replace SHA first.

```bash
set -e
sha=REPLACE_WITH_FULL_SHA
trial=$(mktemp -d)
cd "$trial"
gh release download "nightly-$sha" --repo anshpay/simbox -p '*.whl' -p SHA256SUMS
sha256sum -c SHA256SUMS
python3 -m venv env
env/bin/python -m pip install --no-index --no-deps ./simbox-*.whl
export SIMBOX_HOME="$trial/state"
env/bin/simbox --version
```

Confirm the version ends in `+g` followed by the reviewed SHA. The checksum
detects corruption. Verify the release origin and commit independently.
Keep your existing environment and state backup. Exit this shell to return
to them or repeat with a prior SHA in another fresh directory. Older clients
(including 0.1.5) may reject newer archives. A package downgrade cannot undo
data changes.

## Build without publishing

From a trusted checkout at the reviewed SHA, use a Python 3.12 virtual
environment with Bash, Git, GNU coreutils, tar and diffutils available.

```bash
set -e
sha=$(git rev-parse HEAD)
python -m pip install build==1.3.0 setuptools==80.9.0 wheel==0.45.1
bash scripts/nightly.sh "$sha"
```

The script prints the bundle path under `$SIMBOX_HOME/nightly` (default
`~/.local/share/simbox/nightly`). It ignores uncommitted changes, smoke tests
the installed version and refuses to replace differing output. Review NOTES.md
and SHA256SUMS. Preserve the previous directory for rollback.

## Maintainer dispatch

The Ubuntu publication job uses Bash, Git, GitHub CLI, jq, GNU coreutils
and diffutils. To exercise the release filters locally on Ubuntu with
`/usr/bin/jq`, run `SIMBOX_TEST_REAL_JQ=1 python -m pytest -q tests/test_nightly.py`.
This uses simulated GitHub responses and never publishes.

GitHub requires the workflow on the default branch before manual dispatch.
While it exists only on testing, use the local dry run above. Before enabling
publication, configure the **nightly** environment with required reviewers,
prevent self-review and allow only the protected testing branch. GitHub can
otherwise create an unprotected environment automatically.

Select **Nightly wheel**, branch **testing**, and enter the exact reviewed
tip as `reviewed_sha`. Leave **publish** unchecked for an Actions artifact.
A different branch or SHA fails. To publish, explicitly check **publish**
and have a reviewer confirm the SHA, checks, artifact and notes before approval.
A matching published build is a no-op. A mismatched tag, incomplete release
or different asset digest requires manual investigation. Never overwrite an
old build. Re-run all jobs if an artifact expires.
