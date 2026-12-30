"""
Repositorio de persistencia idempotente para `listings_current`,
`listings_price_history`, `raw_rejected` y `pipeline_runs`.
Compatible con PostgreSQL (Supabase) y SQLite (tests locales/CI).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from data_pipeline.contracts import ListingContract, RejectedListing, validate_listing_batch
from data_pipeline.observability import (
    determine_run_outcome,
    finish_pipeline_run,
    get_trailing_7d_avg_fetched,
    start_pipeline_run,
)


@dataclass
class PortalRunReport:
    run_id: int
    portal: str
    fetched_count: int
    inserted_count: int
    updated_count: int
    rejected_count: int
    status: str
    error_summary: Optional[str]
    should_fail_job: bool

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "portal": self.portal,
            "fetched_count": self.fetched_count,
            "inserted_count": self.inserted_count,
            "updated_count": self.updated_count,
            "rejected_count": self.rejected_count,
            "status": self.status,
            "error_summary": self.error_summary,
            "should_fail_job": self.should_fail_job,
        }


class ListingsRepository:
    """Gestiona upserts idempotentes, histórico diario de precios y cuarentena."""

    def __init__(self, engine: Engine):
        self.engine = engine

    def ensure_sqlite_schema(self) -> None:
        """Crea las 4 tablas del pipeline cuando se ejecuta sobre SQLite en tests o local."""
        if self.engine.dialect.name != "sqlite":
            return
        ddl_statements = [
            """
            CREATE TABLE IF NOT EXISTS pipeline_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                portal TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                fetched_count INTEGER NOT NULL DEFAULT 0,
                inserted_count INTEGER NOT NULL DEFAULT 0,
                updated_count INTEGER NOT NULL DEFAULT 0,
                rejected_count INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'RUNNING',
                error_summary TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS raw_rejected (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER REFERENCES pipeline_runs(id),
                portal TEXT NOT NULL,
                raw_payload TEXT NOT NULL,
                rejection_reason TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS listings_current (
                listing_hash TEXT PRIMARY KEY,
                portal TEXT NOT NULL,
                external_id TEXT,
                url TEXT NOT NULL,
                title TEXT,
                property_type TEXT,
                operation_type TEXT,
                city TEXT,
                neighborhood TEXT,
                currency TEXT NOT NULL CHECK (currency IN ('PYG', 'USD')),
                price NUMERIC NOT NULL CHECK (price > 0),
                area_m2 NUMERIC CHECK (area_m2 IS NULL OR area_m2 > 0),
                bedrooms INTEGER,
                bathrooms INTEGER,
                first_seen_at TEXT NOT NULL,
                last_seen_at TEXT NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT 1
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS listings_price_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                listing_hash TEXT NOT NULL REFERENCES listings_current(listing_hash),
                captured_at DATE NOT NULL,
                currency TEXT NOT NULL,
                price NUMERIC NOT NULL,
                is_active BOOLEAN NOT NULL DEFAULT 1,
                UNIQUE (listing_hash, captured_at)
            )
            """,
        ]
        with self.engine.begin() as conn:
            for stmt in ddl_statements:
                conn.execute(text(stmt))

    def insert_rejected(
        self,
        conn: Connection,
        run_id: int,
        rejected_items: list[RejectedListing],
        created_at: Optional[datetime] = None,
    ) -> int:
        """Envía registros inválidos a `raw_rejected` preservando el payload original."""
        if not rejected_items:
            return 0

        ts = created_at or datetime.now(timezone.utc)
        is_pg = conn.dialect.name == "postgresql"

        for item in rejected_items:
            payload_json = json.dumps(item.raw_payload, ensure_ascii=False, default=str)
            if is_pg:
                conn.execute(
                    text(
                        """
                        INSERT INTO raw_rejected (run_id, portal, raw_payload, rejection_reason, created_at)
                        VALUES (:run_id, :portal, CAST(:raw_payload AS JSONB), :rejection_reason, :created_at)
                        """
                    ),
                    {
                        "run_id": run_id,
                        "portal": item.portal,
                        "raw_payload": payload_json,
                        "rejection_reason": item.rejection_reason,
                        "created_at": ts,
                    },
                )
            else:
                conn.execute(
                    text(
                        """
                        INSERT INTO raw_rejected (run_id, portal, raw_payload, rejection_reason, created_at)
                        VALUES (:run_id, :portal, :raw_payload, :rejection_reason, :created_at)
                        """
                    ),
                    {
                        "run_id": run_id,
                        "portal": item.portal,
                        "raw_payload": payload_json,
                        "rejection_reason": item.rejection_reason,
                        "created_at": ts.isoformat(),
                    },
                )
        return len(rejected_items)

    def upsert_listings(
        self,
        conn: Connection,
        listings: list[ListingContract],
        captured_at: Optional[date] = None,
        seen_at: Optional[datetime] = None,
    ) -> tuple[int, int]:
        """
        Ejecuta upsert atómico e idempotente en `listings_current` (preservando `first_seen_at`)
        y registra el snapshot diario en `listings_price_history`.
        Retorna `(inserted_count, updated_count)`.
        """
        if not listings:
            return 0, 0

        now_ts = seen_at or datetime.now(timezone.utc)
        snap_date = captured_at or now_ts.date()
        is_pg = conn.dialect.name == "postgresql"

        hashes = [item.listing_hash for item in listings if item.listing_hash]
        existing_hashes: set[str] = set()
        if hashes:
            # Consulta previa dentro de la misma transacción para distinguir insert vs update
            placeholders = ", ".join(f":h{i}" for i in range(len(hashes)))
            bind_params = {f"h{i}": h for i, h in enumerate(hashes)}
            rows = conn.execute(
                text(f"SELECT listing_hash FROM listings_current WHERE listing_hash IN ({placeholders})"),
                bind_params,
            ).fetchall()
            existing_hashes = {str(r[0]) for r in rows}

        inserted_count = 0
        updated_count = 0

        for item in listings:
            assert item.listing_hash is not None
            if item.listing_hash in existing_hashes:
                updated_count += 1
            else:
                inserted_count += 1

            seen_param = now_ts if is_pg else now_ts.isoformat()
            date_param = snap_date if is_pg else snap_date.isoformat()

            params = {
                "listing_hash": item.listing_hash,
                "portal": item.portal,
                "external_id": item.external_id,
                "url": item.url,
                "title": item.title,
                "property_type": item.property_type,
                "operation_type": item.operation_type,
                "city": item.city,
                "neighborhood": item.neighborhood,
                "currency": item.currency,
                "price": item.price,
                "area_m2": item.area_m2,
                "bedrooms": item.bedrooms,
                "bathrooms": item.bathrooms,
                "seen_at": seen_param,
            }

            if is_pg:
                conn.execute(
                    text(
                        """
                        INSERT INTO listings_current (
                            listing_hash, portal, external_id, url, title,
                            property_type, operation_type, city, neighborhood,
                            currency, price, area_m2, bedrooms, bathrooms,
                            first_seen_at, last_seen_at, is_active
                        )
                        VALUES (
                            :listing_hash, :portal, :external_id, :url, :title,
                            :property_type, :operation_type, :city, :neighborhood,
                            :currency, :price, :area_m2, :bedrooms, :bathrooms,
                            :seen_at, :seen_at, TRUE
                        )
                        ON CONFLICT (listing_hash) DO UPDATE SET
                            external_id = COALESCE(EXCLUDED.external_id, listings_current.external_id),
                            url = EXCLUDED.url,
                            title = COALESCE(EXCLUDED.title, listings_current.title),
                            property_type = COALESCE(EXCLUDED.property_type, listings_current.property_type),
                            operation_type = COALESCE(EXCLUDED.operation_type, listings_current.operation_type),
                            city = COALESCE(EXCLUDED.city, listings_current.city),
                            neighborhood = COALESCE(EXCLUDED.neighborhood, listings_current.neighborhood),
                            currency = EXCLUDED.currency,
                            price = EXCLUDED.price,
                            area_m2 = COALESCE(EXCLUDED.area_m2, listings_current.area_m2),
                            bedrooms = COALESCE(EXCLUDED.bedrooms, listings_current.bedrooms),
                            bathrooms = COALESCE(EXCLUDED.bathrooms, listings_current.bathrooms),
                            first_seen_at = LEAST(listings_current.first_seen_at, EXCLUDED.first_seen_at),
                            last_seen_at = GREATEST(listings_current.last_seen_at, EXCLUDED.last_seen_at),
                            is_active = TRUE
                        """
                    ),
                    params,
                )
            else:
                conn.execute(
                    text(
                        """
                        INSERT INTO listings_current (
                            listing_hash, portal, external_id, url, title,
                            property_type, operation_type, city, neighborhood,
                            currency, price, area_m2, bedrooms, bathrooms,
                            first_seen_at, last_seen_at, is_active
                        )
                        VALUES (
                            :listing_hash, :portal, :external_id, :url, :title,
                            :property_type, :operation_type, :city, :neighborhood,
                            :currency, :price, :area_m2, :bedrooms, :bathrooms,
                            :seen_at, :seen_at, 1
                        )
                        ON CONFLICT (listing_hash) DO UPDATE SET
                            external_id = COALESCE(excluded.external_id, listings_current.external_id),
                            url = excluded.url,
                            title = COALESCE(excluded.title, listings_current.title),
                            property_type = COALESCE(excluded.property_type, listings_current.property_type),
                            operation_type = COALESCE(excluded.operation_type, listings_current.operation_type),
                            city = COALESCE(excluded.city, listings_current.city),
                            neighborhood = COALESCE(excluded.neighborhood, listings_current.neighborhood),
                            currency = excluded.currency,
                            price = excluded.price,
                            area_m2 = COALESCE(excluded.area_m2, listings_current.area_m2),
                            bedrooms = COALESCE(excluded.bedrooms, listings_current.bedrooms),
                            bathrooms = COALESCE(excluded.bathrooms, listings_current.bathrooms),
                            first_seen_at = MIN(listings_current.first_seen_at, excluded.first_seen_at),
                            last_seen_at = MAX(listings_current.last_seen_at, excluded.last_seen_at),
                            is_active = 1
                        """
                    ),
                    params,
                )

            conn.execute(
                text(
                    """
                    INSERT INTO listings_price_history (
                        listing_hash, captured_at, currency, price, is_active
                    )
                    VALUES (
                        :listing_hash, :captured_at, :currency, :price, :is_active
                    )
                    ON CONFLICT (listing_hash, captured_at) DO UPDATE SET
                        currency = EXCLUDED.currency,
                        price = EXCLUDED.price,
                        is_active = EXCLUDED.is_active
                    """
                ),
                {
                    "listing_hash": item.listing_hash,
                    "captured_at": date_param,
                    "currency": item.currency,
                    "price": item.price,
                    "is_active": True if is_pg else 1,
                },
            )

        return inserted_count, updated_count

    def ingest_portal_batch(
        self,
        portal: str,
        raw_listings: list[dict[str, Any]],
        captured_at: Optional[date] = None,
        seen_at: Optional[datetime] = None,
        fatal_error: Optional[str] = None,
    ) -> PortalRunReport:
        """
        Ejecuta el flujo completo de Data Engineering para un portal:
        1. Abre corrida en `pipeline_runs`.
        2. Valida contratos Pydantic separando válidos y cuarentena (`raw_rejected`).
        3. Persiste válidos en `listings_current` + `listings_price_history` y rechazados en `raw_rejected`.
        4. Evalúa reglas anti-fallos silenciosos (fetched == 0, caída < 50% prom. 7d, 100% rechazados).
        5. Cierra corrida en `pipeline_runs` con conteos auditables.
        """
        self.ensure_sqlite_schema()
        portal_clean = portal.strip().lower()
        now_ts = seen_at or datetime.now(timezone.utc)
        snap_date = captured_at or now_ts.date()

        with self.engine.begin() as conn:
            run_id = start_pipeline_run(conn, portal=portal_clean, started_at=now_ts)

        fetched_count = len(raw_listings)
        inserted_count = 0
        updated_count = 0
        rejected_count = 0

        try:
            with self.engine.begin() as conn:
                if fatal_error is None and fetched_count > 0:
                    batch = validate_listing_batch(raw_listings, default_portal=portal_clean)
                    inserted_count, updated_count = self.upsert_listings(
                        conn,
                        batch.valid,
                        captured_at=snap_date,
                        seen_at=now_ts,
                    )
                    rejected_count = self.insert_rejected(
                        conn,
                        run_id=run_id,
                        rejected_items=batch.rejected,
                        created_at=now_ts,
                    )

                avg_7d = get_trailing_7d_avg_fetched(
                    conn,
                    portal=portal_clean,
                    reference_time=now_ts,
                    exclude_run_id=run_id,
                )
                outcome = determine_run_outcome(
                    fetched_count=fetched_count,
                    inserted_count=inserted_count,
                    updated_count=updated_count,
                    rejected_count=rejected_count,
                    avg_fetched_7d=avg_7d,
                    fatal_error=fatal_error,
                )
                finish_pipeline_run(
                    conn,
                    run_id=run_id,
                    fetched_count=fetched_count,
                    inserted_count=inserted_count,
                    updated_count=updated_count,
                    rejected_count=rejected_count,
                    outcome=outcome,
                    finished_at=datetime.now(timezone.utc) if seen_at is None else now_ts,
                )
        except Exception as exc:
            outcome = determine_run_outcome(
                fetched_count=fetched_count,
                inserted_count=inserted_count,
                updated_count=updated_count,
                rejected_count=rejected_count,
                fatal_error=str(exc),
            )
            with self.engine.begin() as conn:
                finish_pipeline_run(
                    conn,
                    run_id=run_id,
                    fetched_count=fetched_count,
                    inserted_count=inserted_count,
                    updated_count=updated_count,
                    rejected_count=rejected_count,
                    outcome=outcome,
                )

        return PortalRunReport(
            run_id=run_id,
            portal=portal_clean,
            fetched_count=fetched_count,
            inserted_count=inserted_count,
            updated_count=updated_count,
            rejected_count=rejected_count,
            status=outcome.status,
            error_summary=outcome.error_summary,
            should_fail_job=outcome.should_fail_job,
        )
