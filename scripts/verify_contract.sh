#!/usr/bin/env bash
# The only accepted proof of completion. Exit code 0 means every contract test passed and the tests are untouched.
set -uo pipefail
cd "$(dirname "$0")/.."
if ! sha256sum -c tests/CHECKSUMS.sha256; then echo "CONTRACT: FAIL (tests or verifier were modified)"; exit 2; fi
python3 -m pytest tests -q -p no:cacheprovider -rA 2>&1 | tee verify_output.txt
rc=${PIPESTATUS[0]}
if [ "$rc" -eq 0 ]; then echo "CONTRACT: PASS"; else echo "CONTRACT: FAIL (pytest exit $rc)"; fi
exit "$rc"
