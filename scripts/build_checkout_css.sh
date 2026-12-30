#!/usr/bin/env bash
# Build the marketplace checkout Tailwind CSS.
# Rule/purpose: owner rule 19 (all browser via Vue + Tailwind); the
#   checkout page ships generated CSS so it needs no CDN/build at runtime.
# Invocation: bash scripts/build_checkout_css.sh   (any cwd; needs node/npm)
# Inputs: docs/app/checkout/checkout-tailwind.css + class scan of
#   checkout-app.js / index.html (@source directives in the input).
# Output: docs/app/checkout/checkout.css (committed, minified).
# How: Tailwind v4 resolves @import "tailwindcss" from the input file's
#   directory, so sources are copied to a temp build dir with pinned
#   tailwindcss/@tailwindcss/cli 4.3.5 installed (reuses
#   frontend/helia/node_modules when present, else npm install).
# Fail mode: nonzero exit; checkout.css is only replaced on success.
# Evidence: prints output byte size; wiring test asserts generated
#   utilities exist (tests/frontend/checkout.test.cjs).
# Disable/rollback: delete this script + checkout-tailwind.css and
#   restore a hand-written checkout.css; page markup is unaffected.
# Negative control: rename a utility class in checkout-app.js to a
#   bogus one, rebuild, and the wiring test's utility assertions fail.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/docs/app/checkout"
BUILD="$(mktemp -d)"
trap 'rm -rf "$BUILD"' EXIT
cp "$SRC/checkout-tailwind.css" "$SRC/checkout-app.js" "$SRC/index.html" "$BUILD/"
if [ -d "$ROOT/frontend/helia/node_modules/tailwindcss" ]; then
  ln -s "$ROOT/frontend/helia/node_modules" "$BUILD/node_modules"
  CLI="$ROOT/frontend/helia/node_modules/.bin/tailwindcss"
  if [ ! -x "$CLI" ]; then
    (cd "$BUILD" && npm install --no-save --silent \
      tailwindcss@4.3.5 @tailwindcss/cli@4.3.5)
    CLI="$BUILD/node_modules/.bin/tailwindcss"
  fi
else
  (cd "$BUILD" && npm install --no-save --silent \
    tailwindcss@4.3.5 @tailwindcss/cli@4.3.5)
  CLI="$BUILD/node_modules/.bin/tailwindcss"
fi
(cd "$BUILD" && "$CLI" --input checkout-tailwind.css \
  --output checkout.css --minify)
cp "$BUILD/checkout.css" "$SRC/checkout.css"
echo "checkout.css: $(wc -c < "$SRC/checkout.css") bytes (Tailwind v4.3.5)"
