"""Run only against a disposable initialized PostgreSQL database.

Run via tools/run_integration_tests.py, which creates a temporary Compose
project and validates a random database marker before permitting writes.
"""
import os
import threading
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest

from capture import db
from capture.api import service
from capture.detection.config import load_jurisdictions
from capture.detection.runner import run_detection
from capture.detection import runner as detection_runner
from capture.evidence.builder import build_package
from capture.evidence.runner import _safe_filename, _write_files
from capture.projection import project_pending
from capture.projection import projector as projection_module
from tools.rebuild_public_capture import rebuild

pytestmark = pytest.mark.skipif(os.environ.get("RUN_POSTGRES_INTEGRATION") != "1", reason="requires a disposable PostgreSQL database")


@pytest.fixture(scope="session", autouse=True)
def require_disposable_databases():
    token = os.environ.get("INTEGRATION_TEST_TOKEN", "")
    if len(token) != 32 or any(c not in "0123456789abcdef" for c in token):
        pytest.fail("Integration tests require the disposable database marker from tools/run_integration_tests.py")
    targets = [("kalshi", db.DATABASE_URLS["kalshi"]), ("polymarket", db.DATABASE_URLS["polymarket"]),
               ("kalshi_rebuild", os.environ.get("REBUILD_TEST_DESTINATION_URL", "")),
               ("kalshi_rebuild_cli", os.environ.get("REBUILD_TEST_CLI_URL", "")),
               ("kalshi_migration", os.environ.get("MIGRATION_TEST_URL", ""))]
    for source, url in targets:
        try:
            with psycopg.connect(url, connect_timeout=5) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT token, current_database() FROM operations.integration_test_marker")
                    rows = cur.fetchall()
            if rows != [(token, source)]:
                pytest.fail(f"Disposable database marker mismatch: {source}")
        except psycopg.Error as exc:
            pytest.fail(f"Could not verify disposable database marker for {source}: {exc}")


def _envelope(conn, ticker, status=200):
    db.insert_endpoint_response(conn, endpoint_key="kalshi:GET:/markets", request_url="https://example.invalid/markets", request_parameters={}, http_status=status, payload_bytes=b"{}", payload_json={"markets": [{"ticker": ticker, "title": ticker}]})


def test_integration_guard_refuses_missing_token_before_connecting():
    env = {**os.environ, "RUN_POSTGRES_INTEGRATION": "1"}
    env.pop("INTEGRATION_TEST_TOKEN", None)
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests/test_postgres_integration.py::test_classification_filter_uses_latest_detection", "-x"], env=env, capture_output=True, text=True, timeout=30)
    assert result.returncode != 0
    assert "require the disposable database marker" in result.stdout


def test_late_commits_and_2xx_are_projected_once_with_concurrent_workers():
    url = db.DATABASE_URLS["kalshi"]
    with psycopg.connect(url) as slow, psycopg.connect(url) as fast, psycopg.connect(url) as projector:
        _envelope(slow, "LATE")
        _envelope(fast, "EARLY")
        fast.commit()
        assert project_pending(projector)["records"] == 1
        slow.commit()
        _envelope(fast, "CREATED", status=201)
        fast.commit()
        def work():
            with psycopg.connect(url) as worker:
                return project_pending(worker)["records"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sum(pool.map(lambda _: work(), range(2))) == 2
        with projector.cursor() as cur:
            cur.execute("SELECT ticker, count(*) FROM raw.markets GROUP BY ticker ORDER BY ticker")
            assert cur.fetchall() == [("CREATED", 1), ("EARLY", 1), ("LATE", 1)]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                cur.execute("UPDATE raw.endpoint_responses SET payload_sha256 = payload_sha256")
        projector.rollback()


def test_detection_and_evidence_use_the_snapshot_that_matched(tmp_path):
    with psycopg.connect(db.DATABASE_URLS["kalshi"], autocommit=True) as conn:
        jur = load_jurisdictions()
        db.insert_kalshi_market(conn, {"ticker": "EXAMPLE", "title": "Lula"})
        run_detection(conn, jurisdictions=jur, sources=("kalshi_market",))
        db.insert_kalshi_market(conn, {"ticker": "EXAMPLE", "title": "Unrelated weather"})
        pkg = build_package(conn, "kalshi_market", "EXAMPLE", jur["BR"])
        assert pkg["snapshots"]["at_detection"]["raw_json"]["title"] == "Lula"
        assert pkg["snapshots"]["latest"]["raw_json"]["title"] == "Unrelated weather"
        first_file = _write_files(tmp_path, pkg)
        pkg2 = build_package(conn, "kalshi_market", "EXAMPLE", jur["BR"])
        assert _write_files(tmp_path, pkg2) != first_file
        assert first_file.is_file()
        assert _safe_filename("source", "A/B", "a" * 64) != _safe_filename("source", "A?B", "a" * 64)
        run_detection(conn, jurisdictions=jur, sources=("kalshi_market",))
        assert build_package(conn, "kalshi_market", "EXAMPLE", jur["BR"]) is None
        assert not any(x["market_id"] == "EXAMPLE" for x in service.list_detections(conn)["items"])


def test_late_projection_does_not_make_an_older_observation_latest():
    url = db.DATABASE_URLS["kalshi"]
    def capture(conn, title):
        db.insert_endpoint_response(conn, endpoint_key="kalshi:GET:/markets", request_url="https://example.invalid/markets", request_parameters={}, http_status=200, payload_bytes=b"{}", payload_json={"markets": [{"ticker": "ORDER-TEST", "title": title}]})
    with psycopg.connect(url) as slow, psycopg.connect(url) as fast, psycopg.connect(url) as projector:
        capture(slow, "older")
        capture(fast, "newer")
        fast.commit()
        project_pending(projector)
        slow.commit()
        project_pending(projector)
        records = {market_id: payload for _, market_id, payload in db.iter_latest_raw(projector, "kalshi_market")}
        assert records["ORDER-TEST"]["title"] == "newer"


def test_classification_filter_uses_latest_detection():
    with psycopg.connect(db.DATABASE_URLS["kalshi"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO compliance.detections (source, market_id, jurisdiction, classification, matched_entities, detected_at) VALUES ('kalshi_market', 'FILTER-TEST', 'BR', 'prohibited', '[]', now() - interval '1 hour'), ('kalshi_market', 'FILTER-TEST', 'BR', 'needs-manual-review', '[]', now())")
        assert not any(x["market_id"] == "FILTER-TEST" for x in service.list_detections(conn, classification="prohibited")["items"])
        assert any(x["market_id"] == "FILTER-TEST" for x in service.list_detections(conn, classification="needs-manual-review")["items"])


def test_concurrent_detection_passes_do_not_restore_an_older_snapshot(monkeypatch):
    url = db.DATABASE_URLS["kalshi"]
    entered = threading.Event()
    release = threading.Event()
    original = detection_runner.detect

    def wait_for_old(texts, jurisdiction):
        if "Lula OLD-LOCK" in texts:
            entered.set()
            if not release.wait(10):
                raise TimeoutError("test did not release the first pass")
        return original(texts, jurisdiction)

    monkeypatch.setattr(detection_runner, "detect", wait_for_old)
    def scan():
        with psycopg.connect(url, autocommit=True) as conn:
            return run_detection(conn, jurisdictions=load_jurisdictions(), sources=("kalshi_market",))

    with psycopg.connect(url, autocommit=True) as conn:
        db.insert_kalshi_market(conn, {"ticker": "LOCK-TEST", "title": "Lula OLD-LOCK"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(scan)
            assert entered.wait(10)
            db.insert_kalshi_market(conn, {"ticker": "LOCK-TEST", "title": "Unrelated weather"})
            second = pool.submit(scan)
            release.set()
            first.result(timeout=10)
            second.result(timeout=10)
        assert not any(item["market_id"] == "LOCK-TEST" for item in service.list_detections(conn)["items"])


def test_unsupported_response_is_revisited_when_mapping_version_changes(monkeypatch):
    url = db.DATABASE_URLS["kalshi"]
    with psycopg.connect(url) as conn:
        db.insert_endpoint_response(conn, endpoint_key="example:GET:/future", request_url="https://example.invalid/future", request_parameters={}, http_status=200, payload_bytes=b"{}", payload_json={"markets": [{"ticker": "FUTURE", "title": "future"}]})
        conn.commit()
        project_pending(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT disposition FROM operations.projected_responses p JOIN raw.endpoint_responses r ON r._id=p.response_id WHERE r.endpoint_key='example:GET:/future'")
            assert cur.fetchone() == ("unsupported",)
        old_resolver = projection_module.resolve_record_type
        monkeypatch.setattr(projection_module, "PROJECTION_VERSION", projection_module.PROJECTION_VERSION + 1)
        monkeypatch.setattr(projection_module, "resolve_record_type", lambda key: projection_module._project_kalshi_market if key == "example:GET:/future" else old_resolver(key))
        assert project_pending(conn)["records"] == 1
        assert project_pending(conn)["records"] == 0
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw.markets WHERE ticker='FUTURE'")
            assert cur.fetchone() == (1,)


def test_rebuild_into_a_separate_empty_database_preserves_source():
    source_url = db.DATABASE_URLS["kalshi"]
    dest_url = os.environ["REBUILD_TEST_DESTINATION_URL"]
    with psycopg.connect(source_url, autocommit=True) as source:
        _envelope(source, "REBUILD-TEST")
        with source.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw.endpoint_responses")
            source_count = cur.fetchone()[0]
            cur.execute("SELECT _id, payload_sha256, payload_bytes, _observed_at FROM raw.endpoint_responses ORDER BY _id")
            original_rows = cur.fetchall()
    with pytest.raises(ValueError, match="different databases"):
        rebuild(source_url, source_url, "kalshi")
    counts = rebuild(source_url, dest_url, "kalshi")
    assert counts["raw.endpoint_responses"] == source_count
    with psycopg.connect(source_url) as source, psycopg.connect(dest_url) as destination:
        with source.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw.endpoint_responses")
            assert cur.fetchone()[0] == source_count
        with destination.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw.endpoint_responses")
            assert cur.fetchone()[0] == source_count
            cur.execute("SELECT _id, payload_sha256, payload_bytes, _observed_at FROM raw.endpoint_responses ORDER BY _id")
            assert cur.fetchall() == original_rows
            cur.execute("SELECT count(*) FROM raw.markets WHERE ticker = 'REBUILD-TEST'")
            assert cur.fetchone() == (1,)
            cur.execute("INSERT INTO operations.capture_runs (trigger) VALUES ('after-rebuild') RETURNING _id")
            assert cur.fetchone()[0] > 0
    with pytest.raises(ValueError, match="destination is not empty"):
        rebuild(source_url, dest_url, "kalshi")


def test_migration_recovers_legacy_unsupported_responses_without_replaying_supported(monkeypatch):
    with psycopg.connect(os.environ["MIGRATION_TEST_URL"], autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE operations.projected_responses DROP COLUMN disposition, DROP COLUMN projector_version")
            cur.execute("CREATE ROLE kalshi_migration_app NOLOGIN")
        _envelope(conn, "LEGACY-SUPPORTED")
        db.insert_endpoint_response(conn, endpoint_key="example:GET:/future", request_url="https://example.invalid/future", request_parameters={}, http_status=200, payload_bytes=b"{}", payload_json={"markets": [{"ticker": "LEGACY-FUTURE"}]})
        db.insert_kalshi_market(conn, {"ticker": "LEGACY-SUPPORTED"})
        with conn.cursor() as cur:
            cur.execute("INSERT INTO operations.projected_responses (response_id) SELECT _id FROM raw.endpoint_responses")
            migration = (Path(__file__).resolve().parents[1] / "db/migrations/006-projection-disposition.sql").read_text(encoding="utf-8")
            cur.execute(migration)
            cur.execute(migration)  # reapplying must not reset dispositions
    with psycopg.connect(os.environ["MIGRATION_TEST_URL"]) as conn:
        assert project_pending(conn)["records"] == 0
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw.markets WHERE ticker='LEGACY-SUPPORTED'")
            assert cur.fetchone() == (1,)
            cur.execute(migration)
            cur.execute("SELECT count(*) FROM operations.projected_responses WHERE disposition='legacy'")
            assert cur.fetchone() == (0,)
        old_resolver = projection_module.resolve_record_type
        monkeypatch.setattr(projection_module, "PROJECTION_VERSION", projection_module.PROJECTION_VERSION + 1)
        monkeypatch.setattr(projection_module, "resolve_record_type", lambda key: projection_module._project_kalshi_market if key == "example:GET:/future" else old_resolver(key))
        assert project_pending(conn)["records"] == 1
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw.markets WHERE ticker='LEGACY-FUTURE'")
            assert cur.fetchone() == (1,)


def test_rebuild_cli_uses_environment_and_reconstructs_data():
    source_url = db.DATABASE_URLS["kalshi"]
    dest_url = os.environ["REBUILD_TEST_CLI_URL"]
    env = {**os.environ, "REBUILD_SOURCE_URL": source_url, "REBUILD_DESTINATION_URL": dest_url}
    result = subprocess.run([sys.executable, "tools/rebuild_public_capture.py", "--source", "kalshi"], env=env, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    with psycopg.connect(dest_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT count(*) FROM raw.endpoint_responses")
            assert cur.fetchone()[0] > 0
