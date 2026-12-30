# License and provenance

## Origin

Every file in this repository was written from scratch for this task:
the EV fleet routing contract, the multi module service, both correct
implementations, the behaviour and live integration tests, the
synthetic road graph and fixtures, the SQL schema and reference rows,
the milestone graph, and the audit runners. The road graph, chargers
and manifests are synthetic and generated deterministically from seed
416902 by environment/app/seed_roadgraph.py. No real map tiles,
production data, customer data, personal data, or third party source
text was copied in.

## Grant

The repository is released under the MIT License in LICENSE. That
grant explicitly covers use for AI model training, AI model
evaluation, benchmark construction, and modification or adaptation of
the task, tests, fixtures, and documentation, with the copyright and
permission notice retained.

## Dependency inventory

The application image installs the pinned packages in
requirements.lock with pip install --no-cache-dir -r
requirements.lock. Direct dependencies are pg8000 for PostgreSQL
access and redis-py for Redis access. Transitive dependencies are
python-dateutil, scramp, asn1crypto, and six. Every package carries a
permissive license. There are zero GPL, AGPL, LGPL, or MPL
dependencies.

| Component | Version | SPDX license | Source |
| --- | --- | --- | --- |
| Python interpreter | 3.12.7 | PSF-2.0 | python:3.12.7-slim-bookworm base image |
| Debian slim base | bookworm | various permissive | python:3.12.7-slim-bookworm base image |
| pg8000 | 1.31.2 | BSD-3-Clause | requirements.lock direct dependency |
| redis-py | 5.2.1 | MIT | requirements.lock direct dependency |
| python-dateutil | 2.9.0.post0 | Apache-2.0 OR BSD-3-Clause | pg8000 transitive dependency |
| scramp | 1.5.0 | MIT | pg8000 transitive dependency |
| asn1crypto | 1.5.1 | MIT | scramp transitive dependency |
| six | 1.17.0 | MIT | python-dateutil transitive dependency |
| PostgreSQL server | 16.4-alpine | PostgreSQL | postgres:16.4-alpine service image |
| Redis server | 7.2-alpine | BSD-3-Clause | redis:7.2-alpine service image |
| This task code and fixtures | 3.0.0 | MIT | written for this repository |

The audit script audit/check_spdx.py rescans the lock file, imports,
Dockerfile, and compose file and fails if a copyleft name ever
appears. The machine readable inventory lives in
audit/spdx_inventory.json.

## Data statement

All road graph, manifest, vehicle, and reservation data are synthetic
and deterministic. They contain no real names, account numbers, or
internal system identifiers. The compose stack uses local trust
authentication inside its internal network and publishes no ports. It
carries no production credential material.
