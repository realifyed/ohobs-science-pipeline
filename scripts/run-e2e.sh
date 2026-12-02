#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
python=${OSP_E2E_PYTHON:-}
if [[ -z $python ]]; then
    if [[ -x "$root/.venv/bin/python" ]]; then
        python="$root/.venv/bin/python"
    else
        python=python3
    fi
fi
# The module uses the checkout containing this launcher. Preserve caller-relative arguments.
export PYTHONPATH="$root${PYTHONPATH:+:$PYTHONPATH}"
exec "$python" -m scripts.commissioning_e2e --project-root "$root" "$@"
