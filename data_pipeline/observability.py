"""
Observabilidad de corridas (`pipeline_runs`) y detección de fallos silenciosos.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection

VOLUME_DROP_RATIO_THRESHOLD = 0.5


@dataclass
class RunOutcome:
    status: str  # 'SUCCESS' | 'PARTIAL' | 'FAILED'
    error_summary: Optional[str]
    should_fail_job: bool


def start_pipeline_run(
    conn: Connection,
    portal: str,
    started_at: Optional[datetime] = None,
) -> int:
    """Registra el inicio de una ejecución en `pipeline_runs` y retorna su `id`."""
    ts = started_at or datetime.now(timezone.utc)
    dialect = conn.dialect.name

    if dialect == "postgresql":
        row = conn.execute(
            text(
                """
                INSERT INTO pipeline_runs (portal, started_at, status)
                VALUES (:portal, :started_at, 'RUNNING')
                RETURNING id
                """
            ),
            {"portal": portal, "started_at": ts},
        ).fetchone()
        return int(row[0])

    result = conn.execute(
        text(
            """
            INSERT INTO pipeline_runs (portal, started_at, status)
            VALUES (:portal, :started_at, 'RUNNING')
            """
        ),
        {"portal": portal, "started_at": ts.isoformat()},
    )
    return int(result.lastrowid)


def get_trailing_7d_avg_fetched(
    conn: Connection,
    portal: str,
    reference_time: Optional[datetime] = None,
    exclude_run_id: Optional[int] = None,
) -> Optional[float]:
    """
    Calcula el promedio de `fetched_count` en los últimos 7 días para el portal,
    considerando corridas completadas con anuncios extraídos (> 0).
    """
    now_utc = reference_time or datetime.now(timezone.utc)
    since_utc = now_utc - timedelta(days=7)
    since_param = since_utc if conn.dialect.name == "postgresql" else since_utc.isoformat()

    query = """
        SELECT AVG(CAST(fetched_count AS FLOAT))
        FROM pipeline_runs
        WHERE portal = :portal
          AND status IN ('SUCCESS', 'PARTIAL')
          AND fetched_count > 0
          AND started_at >= :since_utc
    """
    params: dict[str, object] = {"portal": portal, "since_utc": since_param}
    if exclude_run_id is not None:
        query += " AND id != :exclude_run_id"
        params["exclude_run_id"] = exclude_run_id

    avg_val = conn.execute(text(query), params).scalar()
    return float(avg_val) if avg_val is not None else None


def determine_run_outcome(
    fetched_count: int,
    inserted_count: int,
    updated_count: int,
    rejected_count: int,
    avg_fetched_7d: Optional[float] = None,
    fatal_error: Optional[str] = None,
) -> RunOutcome:
    """
    Evalúa las reglas anti-fallos silenciosos de la corrida:
    1. Error fatal de ejecución o `fetched_count == 0` -> FAILED (código salida != 0).
    2. `fetched_count > 0` pero 0 registros válidos (100% rechazados por precio 0 / moneda
       corrupta / cambio de HTML) -> FAILED (código salida != 0).
    3. `fetched_count < 0.5 * promedio_ultimos_7_dias` -> PARTIAL con alerta explícita.
    4. Registros enviados a cuarentena (`rejected_count > 0`) con parte válida -> PARTIAL.
    5. Corrida limpia y volumen normal -> SUCCESS.
    """
    if fatal_error:
        return RunOutcome(
            status="FAILED",
            error_summary=f"Error fatal en scraper/pipeline: {fatal_error}",
            should_fail_job=True,
        )

    if fetched_count <= 0:
        return RunOutcome(
            status="FAILED",
            error_summary="Fallo silencioso detectado: fetched_count == 0 (posible bloqueo o cambio de HTML).",
            should_fail_job=True,
        )

    valid_count = inserted_count + updated_count
    if valid_count <= 0:
        return RunOutcome(
            status="FAILED",
            error_summary=(
                f"Fallo de calidad crítico: 0 anuncios válidos de {fetched_count} extraídos "
                f"({rejected_count} rechazados en cuarentena)."
            ),
            should_fail_job=True,
        )

    warnings: list[str] = []
    if avg_fetched_7d is not None and avg_fetched_7d > 0:
        if fetched_count < VOLUME_DROP_RATIO_THRESHOLD * avg_fetched_7d:
            warnings.append(
                f"ALERTA CAÍDA DE VOLUMEN: fetched_count={fetched_count} es menor al 50% "
                f"del promedio 7d ({avg_fetched_7d:.1f}). Posible cambio de selectores HTML."
            )

    if rejected_count > 0:
        warnings.append(
            f"Cuarentena activa: {rejected_count}/{fetched_count} anuncios enviados a raw_rejected."
        )

    if warnings:
        return RunOutcome(
            status="PARTIAL",
            error_summary=" | ".join(warnings),
            should_fail_job=False,
        )

    return RunOutcome(status="SUCCESS", error_summary=None, should_fail_job=False)


def finish_pipeline_run(
    conn: Connection,
    run_id: int,
    fetched_count: int,
    inserted_count: int,
    updated_count: int,
    rejected_count: int,
    outcome: RunOutcome,
    finished_at: Optional[datetime] = None,
) -> None:
    """Actualiza `pipeline_runs` con los conteos reales y el estado final."""
    ts = finished_at or datetime.now(timezone.utc)
    ts_param = ts if conn.dialect.name == "postgresql" else ts.isoformat()

    conn.execute(
        text(
            """
            UPDATE pipeline_runs
            SET finished_at = :finished_at,
                fetched_count = :fetched_count,
                inserted_count = :inserted_count,
                updated_count = :updated_count,
                rejected_count = :rejected_count,
                status = :status,
                error_summary = :error_summary
            WHERE id = :run_id
            """
        ),
        {
            "finished_at": ts_param,
            "fetched_count": fetched_count,
            "inserted_count": inserted_count,
            "updated_count": updated_count,
            "rejected_count": rejected_count,
            "status": outcome.status,
            "error_summary": outcome.error_summary,
            "run_id": run_id,
        },
    )
