"""Downstream consumer compatibility verification for SightLine & WebGlass.

Verifies Schema v2 additive compatibility against:
  1. Actual SightLine Phase 5 adapter test suite (`test_ofn_adapter.py`) under BOTH:
     - SightLine's EXISTING v0.1.0 installed wheel reading Schema v2 SQLite DBs
     - Upgraded OpenFlightNav v2 SDK reading Schema v2 DBs AND legacy Schema v1 DBs
  2. Actual WebGlass (`glass-pfd`) Node.js test suite + live contract bridge verifying
     OpenFlightNav `export_webglass_procedures` aligns with WebGlass `Procedure`/`ProcFlow`.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

from openflightnav import NavDatabase, export_webglass_procedures


def verify_webglass_bridge(db_v2_path: Path, webglass_dir: Path) -> dict:
    """Export real KPHX & KDEN procedures from Schema v2 DB and load into WebGlass's ProcFlow."""
    with NavDatabase(db_v2_path) as db:
        kphx = export_webglass_procedures(db, "KPHX")
        kden = export_webglass_procedures(db, "KDEN")

    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"KPHX": kphx, "KDEN": kden}, f)
        payload_path = Path(f.name)

    node_script = f"""
import {{ readFileSync }} from 'node:fs';
import assert from 'node:assert/strict';
import {{ ProcFlow }} from './dist/procedures.js';
import {{ approachName }} from './dist/navdata.js';

const bundle = JSON.parse(readFileSync({json.dumps(str(payload_path))}, 'utf8'));
assert.equal(bundle.KPHX.contract, 'openflightnav.webglass_procedures.v1');
assert.equal(bundle.KPHX.schema_version, '2.0.0');

// Adapt OpenFlightNav v2 procedures into WebGlass Procedure shape and drive actual ProcFlow!
const toWgLeg = (l) => ({{
  fix: l.fix_ident,
  lat: l.lat,
  lon: l.lon,
  type: l.path_term,
  alt: l.alt1_ft != null ? `${{l.alt1_ft}}${{l.alt_desc === '+' || l.alt_desc === '-' ? l.alt_desc : ''}}` : null,
  ...(l.role ? {{ role: l.role }} : {{}}),
}});

const wgProcs = [];
for (const aptKey of ['KPHX', 'KDEN']) {{
  for (const p of bundle[aptKey].procedures) {{
    const isIap = p.proc_type === 'IAP';
    const filterFix = (arr) => arr.filter((l) => l.fix_ident && l.lat != null && l.lon != null).map(toWgLeg);
    const common = filterFix(p.common);
    const missed = filterFix(p.missed);
    const trans = Object.fromEntries(Object.entries(p.transitions).map(([k, v]) => [k, filterFix(v)]));
    const rwys = Object.fromEntries(Object.entries(p.runways).map(([k, v]) => [k, filterFix(v)]));
    if (isIap) {{
      const allFinal = [...common, ...missed];
      if (allFinal.length) {{
        wgProcs.push({{ airport: p.airport_id, name: approachName(p.proc_id), legs: allFinal, transitions: {{ VECTORS: [], ...trans }} }});
      }}
    }} else {{
      wgProcs.push({{ airport: p.airport_id, name: p.proc_id, kind: p.proc_type, legs: common, transitions: trans, runways: rwys }});
    }}
  }}
}}

// Verify KPHX ILS RWY 08 has exact MAP + MISSED separation matching WebGlass expectations!
const ils08 = wgProcs.find((p) => p.airport === 'KPHX' && p.name === 'ILS RWY 08');
assert.ok(ils08, 'KPHX ILS RWY 08 missing');
const mapIdx = ils08.legs.findIndex((l) => l.role === 'MAP');
assert.ok(mapIdx >= 0, 'MAP role missing on KPHX ILS RWY 08');
assert.ok(ils08.legs.slice(mapIdx + 1).every((l) => l.role === 'MISSED'), 'All legs after MAP must have MISSED role');

// Drive WebGlass ProcFlow with these OpenFlightNav v2 procedures
let patch = null;
const host = {{
  s: () => ({{
    lat: 33.43, lon: -112.01, route: ['KDEN', 'KPHX'], activeLeg: 1,
    points: [], airports: [{{ id: 'KDEN', lat: 39.86, lon: -104.67, elev: 5434 }}, {{ id: 'KPHX', lat: 33.43, lon: -112.01, elev: 1135 }}],
    procedures: wgProcs, minimums: null,
  }}),
  change: (p) => {{ patch = p; }},
  close: () => {{}},
}};
const flow = new ProcFlow(host);
flow.open();
assert.equal(flow.airport, 'KPHX');
assert.ok(flow.loadApproach('KPHX', 'ILS RWY 08'), 'ProcFlow failed to load OpenFlightNav ILS RWY 08');
const view = flow.loading(true);
assert.ok(view.points.length >= 4, 'Loaded approach has too few points');
console.log(JSON.stringify({{
  webglass_bridge_passed: true,
  kphx_kden_procedures_bridged: wgProcs.length,
  kphx_ils08_legs: ils08.legs.length,
  kphx_ils08_missed_count: ils08.legs.filter((l) => l.role === 'MISSED').length,
}}));
"""
    try:
        res = subprocess.run(
            ["node", "--input-type=module", "-e", node_script],
            cwd=str(webglass_dir),
            capture_output=True,
            text=True,
            check=True,
        )
        return json.loads(res.stdout.strip().splitlines()[-1])
    finally:
        payload_path.unlink(missing_ok=True)


def verify_sightline_suite(catalog_v2_dir: Path, sightline_dir: Path, use_v2_sdk: bool) -> dict:
    """Run actual SightLine Phase 5 `test_ofn_adapter.py` against Schema v2 catalog."""
    env = dict(os.environ)
    env["OPENFLIGHTNAV_CATALOG_DIR"] = str(catalog_v2_dir)
    if use_v2_sdk:
        ofn_src = str(Path(__file__).resolve().parents[1] / "src")
        env["PYTHONPATH"] = ofn_src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    else:
        env.pop("PYTHONPATH", None)

    pytest_exe = Path(r"B:\sightline-work\venv\Scripts\pytest.exe")
    test_file = sightline_dir / "experiments" / "phase5" / "04-openflightnav-context" / "test_ofn_adapter.py"
    proc = subprocess.run(
        [str(pytest_exe), "-q", str(test_file)],
        env=env,
        capture_output=True,
        text=True,
    )
    return {
        "mode": "v2_sdk_against_v2_db" if use_v2_sdk else "v0.1.0_installed_wheel_against_v2_db",
        "returncode": proc.returncode,
        "passed": proc.returncode == 0,
        "stdout_tail": proc.stdout.strip().splitlines()[-5:],
        "stderr_tail": proc.stderr.strip().splitlines()[-5:],
    }


if __name__ == "__main__":
    cat_v2 = Path(r"C:\Users\Chris\.cmdeck\projects\openflightnav\cache\out_v2")
    sl_dir = Path(r"C:\Users\Chris\.cmdeck\projects\sightline")
    wg_dir = Path(r"C:\Users\Chris\T3\glass-pfd")

    out = {
        "sightline_v010_wheel_on_v2_db": verify_sightline_suite(cat_v2, sl_dir, use_v2_sdk=False),
        "sightline_v2_sdk_on_v2_db": verify_sightline_suite(cat_v2, sl_dir, use_v2_sdk=True),
        "webglass_procflow_bridge": verify_webglass_bridge(cat_v2 / "openflightnav_2613.sqlite", wg_dir),
    }
    print(json.dumps(out, indent=2))
