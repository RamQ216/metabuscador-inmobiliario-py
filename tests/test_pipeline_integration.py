"""
Tests de integración del repositorio idempotente, histórico de precios,
cuarentena `raw_rejected` y reglas de observabilidad anti-fallos silenciosos.
"""

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import create_engine, text

from data_pipeline.repository import ListingsRepository


def _build_sqlite_repo() -> ListingsRepository:
    engine = create_engine("sqlite:///:memory:")
    repo = ListingsRepository(engine)
    repo.ensure_sqlite_schema()
    return repo


def test_idempotent_upsert_preserves_first_seen_and_tracks_price_history():
    repo = _build_sqlite_repo()
    day1 = datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc)
    day2 = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)

    raw_day1 = [
        {
            "portal": "remax",
            "external_id": "RMX-301",
            "url": "https://www.remax.com.py/propiedades/dpto-live-boggiani-301",
            "title": "Dpto 2 Dorm Live Boggiani",
            "property_type": "Departamento",
            "operation_type": "alquiler",
            "city": "Asunción",
            "neighborhood": "Villa Morra",
            "currency": "USD",
            "price": 750.0,
            "area_m2": 78.0,
            "bedrooms": 2,
            "bathrooms": 2,
        },
        # Registro corrupto que debe ir a raw_rejected
        {
            "portal": "remax",
            "external_id": "RMX-BAD",
            "url": "https://www.remax.com.py/propiedades/bad",
            "city": "Asunción",
            "currency": "USD",
            "price": 0,
        },
    ]

    report1 = repo.ingest_portal_batch(
        portal="remax",
        raw_listings=raw_day1,
        captured_at=date(2026, 12, 20),
        seen_at=day1,
    )
    assert report1.fetched_count == 2
    assert report1.inserted_count == 1
    assert report1.updated_count == 0
    assert report1.rejected_count == 1
    assert report1.status == "PARTIAL"
    assert report1.should_fail_job is False

    # Día 2: Rebaja de precio de 750 USD a 700 USD en el mismo anuncio
    raw_day2 = [
        {
            **raw_day1[0],
            "price": 700.0,
        }
    ]
    report2 = repo.ingest_portal_batch(
        portal="remax",
        raw_listings=raw_day2,
        captured_at=date(2026, 12, 21),
        seen_at=day2,
    )
    assert report2.inserted_count == 0
    assert report2.updated_count == 1
    assert report2.rejected_count == 0
    assert report2.status == "SUCCESS"

    with repo.engine.connect() as conn:
        current_row = conn.execute(
            text("SELECT price, first_seen_at, last_seen_at FROM listings_current")
        ).fetchone()
        assert float(current_row[0]) == 700.0
        assert current_row[1] == day1.isoformat()
        assert current_row[2] == day2.isoformat()

        history_rows = conn.execute(
            text("SELECT captured_at, price FROM listings_price_history ORDER BY captured_at ASC")
        ).fetchall()
        assert len(history_rows) == 2
        assert float(history_rows[0][1]) == 750.0
        assert float(history_rows[1][1]) == 700.0

        rejected_rows = conn.execute(
            text("SELECT portal, rejection_reason FROM raw_rejected")
        ).fetchall()
        assert len(rejected_rows) == 1
        assert rejected_rows[0][0] == "remax"


def test_silent_failure_zero_fetched_marks_failed_and_fails_ci():
    repo = _build_sqlite_repo()
    report = repo.ingest_portal_batch(portal="infocasas", raw_listings=[])
    assert report.status == "FAILED"
    assert report.should_fail_job is True
    assert "fetched_count == 0" in (report.error_summary or "")


def test_volume_drop_below_half_of_7d_average_triggers_partial_alert():
    repo = _build_sqlite_repo()
    base_time = datetime(2026, 12, 20, 3, 0, tzinfo=timezone.utc)

    # Simula 3 días previos con 10 anuncios válidos por corrida
    for day_offset in range(3):
        ts = base_time + timedelta(days=day_offset)
        batch = [
            {
                "portal": "infocasas",
                "external_id": f"IC-{i}",
                "url": f"https://www.infocasas.com.py/aviso/{i}",
                "city": "Asunción",
                "neighborhood": "Villa Morra",
                "property_type": "Departamento",
                "operation_type": "alquiler",
                "currency": "PYG",
                "price": 5_000_000.0 + i * 100_000,
                "area_m2": 75.0,
            }
            for i in range(10)
        ]
        r = repo.ingest_portal_batch(
            portal="infocasas",
            raw_listings=batch,
            captured_at=ts.date(),
            seen_at=ts,
        )
        assert r.status == "SUCCESS"

    # Día 4: solo 3 anuncios (< 0.5 * 10 = 5) -> debe disparar alerta PARTIAL
    ts_drop = base_time + timedelta(days=3)
    small_batch = [
        {
            "portal": "infocasas",
            "external_id": f"IC-{i}",
            "url": f"https://www.infocasas.com.py/aviso/{i}",
            "city": "Asunción",
            "neighborhood": "Villa Morra",
            "property_type": "Departamento",
            "operation_type": "alquiler",
            "currency": "PYG",
            "price": 5_000_000.0,
            "area_m2": 75.0,
        }
        for i in range(3)
    ]
    drop_report = repo.ingest_portal_batch(
        portal="infocasas",
        raw_listings=small_batch,
        captured_at=ts_drop.date(),
        seen_at=ts_drop,
    )
    assert drop_report.status == "PARTIAL"
    assert "ALERTA CAÍDA DE VOLUMEN" in (drop_report.error_summary or "")
    assert drop_report.should_fail_job is False
