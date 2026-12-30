"""Static checks for the live compose stack and application image."""
import argparse
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", default="")
    args = parser.parse_args()
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    solve_block = compose.split("  solve:", 1)[1].split("  verify:", 1)[0]
    verify_block = compose.split("  verify:", 1)[1]
    checks = {
        "postgres_16_4_image": "postgres:16.4-alpine" in compose,
        "redis_image": "redis:7.2-alpine" in compose,
        "db_healthcheck": "pg_isready" in compose,
        "cache_healthcheck": "redis-cli" in compose,
        "api_healthcheck": "/health" in compose,
        "healthy_dependencies": compose.count("service_healthy") >= 5,
        "bridge_internal_network": (
            "driver: bridge" in compose and "internal: true" in compose),
        "no_network_mode_none": "network_mode: none" not in compose,
        "sql_init_mount": "/docker-entrypoint-initdb.d" in compose,
        "no_published_ports": "ports:" not in compose,
        "pghost_env": "PGHOST: db" in compose,
        "redis_host_env": "REDIS_HOST: cache" in compose,
        "api_base_url_env": "API_BASE_URL: http://api:8080" in compose,
        "live_required_env": "REQUIRE_LIVE_INFRA" in compose,
        "solve_mounts_only_environment": (
            "./environment:/app/environment" in solve_block
            and "./tests" not in solve_block
            and "./solution" not in solve_block
            and "./audit" not in solve_block),
        "verify_waits_for_api": "api:" in verify_block,
        "dockerfile_copies_requirements": "COPY requirements.lock" in dockerfile,
        "dockerfile_installs_requirements": (
            "pip install --no-cache-dir -r requirements.lock" in dockerfile),
        "dockerfile_env_flags": (
            "PYTHONDONTWRITEBYTECODE=1" in dockerfile
            and "PYTHONUNBUFFERED=1" in dockerfile),
        "dockerfile_copies_environment": "COPY environment/" in dockerfile,
        "dockerfile_copies_db_init": "COPY db/init/" in dockerfile,
        "dockerfile_copies_fixtures": "COPY fixtures/" in dockerfile,
        "dockerfile_copies_instruction": "COPY instruction.md" in dockerfile,
    }
    for forbidden in ("COPY tests", "COPY solution", "COPY checkpoints",
                      "COPY audit", "COPY verifier", "COPY milestones",
                      "COPY verification"):
        checks["dockerfile_excludes_%s" % forbidden.split()[1]] = (
            forbidden not in dockerfile)
    sql_files = sorted((ROOT / "db" / "init").glob("*.sql"))
    checks["sql_init_single_file"] = len(sql_files) == 1
    checks["sql_single_directory"] = not (ROOT / "db" / "migrations").exists()
    checks["no_environment_db_copy"] = not (ROOT / "environment" / "db").exists()
    combined_sql = "\n".join(
        path.read_text(encoding="utf-8") for path in sql_files)
    checks["sql_schema"] = "CREATE TABLE" in combined_sql
    checks["sql_indexes"] = "CREATE INDEX" in combined_sql
    checks["sql_reference_rows"] = "INSERT INTO tariff_plans" in combined_sql
    for name, ok in sorted(checks.items()):
        print("%s: %s" % (name, ok))
    if args.out_dir:
        out_dir = pathlib.Path(args.out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "compose_report.json").write_text(
            json.dumps(checks, indent=2, sort_keys=True) + "\n",
            encoding="utf-8")
    return 0 if all(checks.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
