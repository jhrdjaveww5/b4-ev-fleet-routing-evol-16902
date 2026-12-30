"""SPDX and copyleft scan over declared dependencies and imports."""
import argparse
import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BANNED = [
    "psycopg2",
    "certifi",
    "mysqlclient",
    "gpl",
    "agpl",
    "lgpl",
    "mpl-2",
    "mozilla public",
]
ALLOWED_THIRD_PARTY = {"pg8000", "redis"}
COMPONENTS = [
    {"name": "python", "version": "3.12.7", "spdx": "PSF-2.0"},
    {"name": "pg8000", "version": "1.31.2", "spdx": "BSD-3-Clause"},
    {"name": "redis", "version": "5.2.1", "spdx": "MIT"},
    {"name": "python-dateutil", "version": "2.9.0.post0",
     "spdx": "Apache-2.0 OR BSD-3-Clause"},
    {"name": "scramp", "version": "1.5.0", "spdx": "MIT"},
    {"name": "asn1crypto", "version": "1.5.1", "spdx": "MIT"},
    {"name": "six", "version": "1.17.0", "spdx": "MIT"},
    {"name": "postgres", "version": "16.4-alpine", "spdx": "PostgreSQL"},
    {"name": "redis-server", "version": "7.2-alpine",
     "spdx": "BSD-3-Clause"},
    {"name": "b4-ev-fleet-routing-evol-16902", "version": "3.0.0",
     "spdx": "MIT"},
]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()
    requirements = (ROOT / "requirements.lock").read_text(encoding="utf-8")
    declared = [
        line.strip() for line in requirements.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    imports = set()
    for folder in ("environment", "tests", "audit", "solution"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imports.update(alias.name.split(".")[0]
                                   for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module \
                        and not node.level:
                    imports.add(node.module.split(".")[0])
    local = {"app", "harness", "fleet_routing"}
    third_party = sorted(imports - set(sys.stdlib_module_names) - local)
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    haystack = (requirements + "\n" + dockerfile + "\n" + compose).lower()
    banned_hits = [name for name in BANNED if name in haystack]
    inventory = {
        "components": COMPONENTS,
        "declared_requirements": declared,
        "third_party_imports": third_party,
        "copyleft_hits": banned_hits,
        "dockerfile_installs_packages": "pip install" in dockerfile,
    }
    out = None
    if args.out:
        out = pathlib.Path(args.out)
    elif args.out_dir:
        out = pathlib.Path(args.out_dir) / "spdx_inventory.json"
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(inventory, indent=2) + "\n",
                       encoding="utf-8")
    print(json.dumps(inventory, sort_keys=True))
    expected = {
        "pg8000==1.31.2",
        "redis==5.2.1",
        "python-dateutil==2.9.0.post0",
        "scramp==1.5.0",
        "asn1crypto==1.5.1",
        "six==1.17.0",
    }
    ok = set(declared) == expected
    ok = ok and set(third_party) <= ALLOWED_THIRD_PARTY
    ok = ok and not banned_hits
    ok = ok and inventory["dockerfile_installs_packages"]
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
