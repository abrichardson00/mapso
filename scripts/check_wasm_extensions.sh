#!/usr/bin/env bash
# Is mapso runnable in a WASM (Pyodide) marimo notebook yet? See TODO -> "WASM export".
#
# mapso needs DuckDB's `spatial` extension (all ST_* functions) and wants `httpfs` (remote
# range reads). Pyodide's DuckDB reports its extension platform as `wasm_eh_pyodide`, and as
# of 2026-11-03 DuckDB publishes NO extensions for it. The `wasm_eh` builds (for DuckDB-Wasm,
# the JS package) exist but do not link into Pyodide's DuckDB (different toolchain ABI:
# LinkError on "__multi3"). This script checks whether that has changed.
#
# usage: scripts/check_wasm_extensions.sh [pyodide-version]   (default: latest on npm)
set -euo pipefail

pyodide="${1:-$(curl -sS https://data.jsdelivr.com/v1/package/npm/pyodide \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["tags"]["latest"])')}"

duckdb=$(curl -sS "https://cdn.jsdelivr.net/pyodide/v${pyodide}/full/pyodide-lock.json" \
  | python3 -c 'import json,sys; p=json.load(sys.stdin)["packages"]; print(p["duckdb"]["version"] if "duckdb" in p else "")')

if [[ -z "$duckdb" ]]; then
  echo "Pyodide ${pyodide} ships no duckdb package"
  exit 1
fi
echo "Pyodide ${pyodide} ships duckdb ${duckdb}"

status() { curl -s -o /dev/null -I -w "%{http_code}" "$1"; }
ok=1
for ext in spatial httpfs; do
  pyo=$(status "https://extensions.duckdb.org/v${duckdb}/wasm_eh_pyodide/${ext}.duckdb_extension.gz")
  js=$(status "https://extensions.duckdb.org/v${duckdb}/wasm_eh/${ext}.duckdb_extension.wasm")
  printf "  %-8s wasm_eh_pyodide (Pyodide): %s   wasm_eh (DuckDB-Wasm JS): %s\n" "$ext" "$pyo" "$js"
  [[ "$pyo" == "200" ]] || ok=0
done

if [[ $ok == 1 ]]; then
  echo "=> Pyodide builds are published. Next: confirm INSTALL/LOAD spatial in a marimo WASM notebook (TODO -> WASM export)."
else
  echo "=> still blocked: no wasm_eh_pyodide build published."
fi
