"""
Orquestador de extracción conectado a la capa de Data Engineering (`data_pipeline`)
y sincronizado con las tablas transaccionales 3FN del backend Flask (Render).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Optional

# Garantiza que `data_pipeline` sea importable incluso cuando Gunicorn/Flask corre desde `./backend`
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.models import db  # noqa: E402
from app.services.deduplication import procesar_y_guardar_publicacion  # noqa: E402
from data_pipeline.contracts import ListingContract, validate_listing_batch  # noqa: E402
from data_pipeline.repository import ListingsRepository, PortalRunReport  # noqa: E402
from scrapers.scraper_infocasas import extraer_avisos_infocasas  # noqa: E402
from scrapers.scraper_remax import extraer_avisos_remax  # noqa: E402

AGENCY_ID_BY_PORTAL = {
    "remax": 1,
    "infocasas": 2,
}


def _contract_to_legacy_3fn_payload(
    contract: ListingContract,
    raw_by_url: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Convierte un `ListingContract` validado al formato esperado por el motor 3FN."""
    source_raw = raw_by_url.get(contract.url, {})
    return {
        "agencia_id": source_raw.get("agencia_id") or AGENCY_ID_BY_PORTAL.get(contract.portal, 1),
        "url_externa": contract.url,
        "titulo_original": contract.title or f"Propiedad en {contract.neighborhood or contract.city}",
        "descripcion": source_raw.get("descripcion", f"Extraído desde {contract.portal}"),
        "tipo_inmueble": contract.property_type or "Departamento",
        "nombre_edificio": source_raw.get("nombre_edificio"),
        "barrio_nombre": contract.neighborhood or contract.city or "Villa Morra",
        "tipo_operacion": contract.operation_type or "alquiler",
        "moneda_original": contract.currency,
        "precio_original": contract.price,
        "expensas_original": float(source_raw.get("expensas_original") or 0.0),
        "dormitorios": contract.bedrooms if contract.bedrooms is not None else 1,
        "banos": contract.bathrooms if contract.bathrooms is not None else 1,
        "superficie_m2": contract.area_m2 if contract.area_m2 is not None else 60.0,
        "imagen_url": source_raw.get("imagen_url"),
    }


def ejecutar_pipeline_scraping(
    limite: int = 25,
    allow_fallback: Optional[bool] = None,
    strict_exit: bool = False,
) -> dict[str, Any]:
    """
    Orquesta la ejecución de los scrapers de RE/MAX e InfoCasas:
    1. Valida contratos con Pydantic y registra trazabilidad en `pipeline_runs`,
       `listings_current`, `listings_price_history` y `raw_rejected`.
    2. Sincroniza únicamente los anuncios válidos con las tablas 3FN (`inmuebles`
       y `publicaciones`) evitando cualquier inserción corrupta en la web.
    3. Si `strict_exit=True` y algún portal falla (`fetched_count == 0` o 0 válidos),
       termina con código de salida != 0 para bloquear falsos verdes en GitHub Actions.
    """
    repo = ListingsRepository(db.engine)
    portal_extractors = [
        ("remax", extraer_avisos_remax),
        ("infocasas", extraer_avisos_infocasas),
    ]

    reports: list[PortalRunReport] = []
    nuevos_procesados = 0
    duplicados_agrupados = 0

    for portal_name, extractor_fn in portal_extractors:
        fatal_err: Optional[str] = None
        raw_items: list[dict[str, Any]] = []
        try:
            raw_items = extractor_fn(limite=limite, allow_fallback=allow_fallback)
        except Exception as exc:
            fatal_err = str(exc)

        report = repo.ingest_portal_batch(
            portal=portal_name,
            raw_listings=raw_items,
            fatal_error=fatal_err,
        )
        reports.append(report)

        if fatal_err is None and raw_items:
            batch = validate_listing_batch(raw_items, default_portal=portal_name)
            raw_lookup = {
                str(r.get("url") or r.get("url_externa") or "").strip(): r
                for r in raw_items
            }
            for valid_contract in batch.valid:
                legacy_payload = _contract_to_legacy_3fn_payload(valid_contract, raw_lookup)
                _, fue_agrupado = procesar_y_guardar_publicacion(legacy_payload)
                nuevos_procesados += 1
                if fue_agrupado:
                    duplicados_agrupados += 1

    has_failures = any(r.should_fail_job for r in reports)
    summary = {
        "total_extraidos": nuevos_procesados,
        "duplicados_cruzados": duplicados_agrupados,
        "fetched_count": sum(r.fetched_count for r in reports),
        "inserted_count": sum(r.inserted_count for r in reports),
        "updated_count": sum(r.updated_count for r in reports),
        "rejected_count": sum(r.rejected_count for r in reports),
        "has_failures": has_failures,
        "pipeline_runs": [r.to_dict() for r in reports],
    }

    if strict_exit and has_failures:
        raise SystemExit(1)

    return summary
