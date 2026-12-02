#!/usr/bin/env bash
# Runs the web unit tests with `apps/web` as the working directory.
#
# Why this wrapper exists: `node --test --import tsx` resolves `jsdom` (and the
# app's own dependencies) from each test file's location. A test file sitting in
# `tests/web/unit` therefore cannot see `apps/web/node_modules`, and the suite
# would fail with MODULE_NOT_FOUND before a single assertion ran. The runner
# therefore copies the unit tests into a scratch directory inside `apps/web`,
# runs them there, and removes the copy even if a test fails.
#
# Usage: tests/web/unit/run.sh [extra node --test args]
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../../.." && pwd)
scratch="$root/apps/web/.unit-tests"

cleanup() { rm -rf "$scratch"; }
trap cleanup EXIT INT TERM

rm -rf "$scratch"
mkdir -p "$scratch"
cp "$here"/*.ts "$scratch"/

cd "$root/apps/web"
# `exec` would replace this shell and skip the EXIT trap, leaving the scratch
# copies behind; run the tests in a subshell so cleanup always happens.
node --test --import tsx "$@" ".unit-tests/*.test.ts"
