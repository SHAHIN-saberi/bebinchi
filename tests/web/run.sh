#!/usr/bin/env bash
# Runs the web suites with `apps/web` as the working directory.
#
# Two environment quirks are handled here, and both are load-bearing:
#
# 1. **Module resolution.** `node --import tsx` resolves `jsdom`, `react`, and
#    the app's other dependencies from each *file's* location, so a suite under
#    `tests/web/` cannot see `apps/web/node_modules` and fails with
#    MODULE_NOT_FOUND. Each layer is therefore copied into `.web-tests/` inside
#    `apps/web` and its `../../../apps/web/src/…` specifiers are rewritten to
#    `../../src/…` for the copy. The sources keep the specifier the TypeScript
#    compiler checks.
# 2. **The JSX transform.** `tsx` reads `apps/web/tsconfig.json`, which carries
#    the app's real compiler options (`verbatimModuleSyntax`, `noUnusedLocals`,
#    the `jsdom` path alias) and *not* a `jsx` mode that suites rely on, so a
#    TSX test compiles to `React.createElement` without an import. Component
#    suites therefore start with `import React from "react";` and the run
#    below does not try to out-guess the compiler configuration.
#
# Usage:
#   tests/web/run.sh              # unit + components
#   tests/web/run.sh unit         # pure logic only
#   tests/web/run.sh components   # React DOM only
set -euo pipefail
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
root=$(cd "$here/../.." && pwd)
layer="${1:-all}"
scratch="$root/apps/web/.web-tests"

cleanup() { rm -rf "$scratch"; }
trap cleanup EXIT INT TERM

rm -rf "$scratch"
mkdir -p "$scratch/unit" "$scratch/components"

# `helpers.ts` is copied into both layers so its import path is identical in
# either; `setup-dom.mjs` sits at the scratch root because `--import` needs a
# path, not a module name.
cp "$here"/unit/*.ts "$scratch/unit/" 2>/dev/null || true
cp "$here"/unit/helpers.ts "$scratch/components/" 2>/dev/null || true
cp "$here"/components/*.test.tsx "$scratch/components/" 2>/dev/null || true
cp "$here"/setup-dom.mjs "$scratch/setup-dom.mjs"

# Scratch only: real sources are two levels up from `.web-tests/<layer>/`.
find "$scratch" -type f \( -name '*.ts' -o -name '*.tsx' \) \
  -exec sed -i 's#\.\./\.\./\.\./apps/web/src/#../../src/#g' {} +

cd "$root/apps/web"

status=0
if [[ "$layer" == "unit" || "$layer" == "all" ]]; then
  node --test --import tsx ".web-tests/unit/*.test.ts" || status=$?
fi
if [[ "$layer" == "components" || "$layer" == "all" ]]; then
  if compgen -G ".web-tests/components/*.test.tsx" > /dev/null; then
    node --import tsx --import=./.web-tests/setup-dom.mjs \
      --test ".web-tests/components/*.test.tsx" || status=$?
  else
    echo "no component tests yet (tests/web/components/)"
  fi
fi
exit "$status"
