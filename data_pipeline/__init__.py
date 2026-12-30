"""
Paquete de Data Engineering para metabuscador-inmobiliario-py.

Provee contratos estrictos (Pydantic), normalización de moneda/superficie/zonas,
deduplicación determinística por SHA-256, cuarentena de datos inválidos y
observabilidad de corridas en PostgreSQL / Supabase.
"""

from data_pipeline.contracts import (
    BatchValidationResult,
    ListingContract,
    RejectedListing,
    validate_listing,
    validate_listing_batch,
)
from data_pipeline.deduplicator import canonicalize_url, generate_listing_hash
from data_pipeline.normalizer import (
    normalize_city,
    normalize_currency,
    normalize_neighborhood,
    normalize_operation_type,
    normalize_portal,
    normalize_property_type,
    normalize_raw_listing,
    parse_area_m2,
    parse_price_amount,
)
from data_pipeline.observability import (
    RunOutcome,
    determine_run_outcome,
    finish_pipeline_run,
    get_trailing_7d_avg_fetched,
    start_pipeline_run,
)
from data_pipeline.repository import ListingsRepository, PortalRunReport

__all__ = [
    "BatchValidationResult",
    "ListingContract",
    "ListingsRepository",
    "PortalRunReport",
    "RejectedListing",
    "RunOutcome",
    "canonicalize_url",
    "determine_run_outcome",
    "finish_pipeline_run",
    "generate_listing_hash",
    "get_trailing_7d_avg_fetched",
    "normalize_city",
    "normalize_currency",
    "normalize_neighborhood",
    "normalize_operation_type",
    "normalize_portal",
    "normalize_property_type",
    "normalize_raw_listing",
    "parse_area_m2",
    "parse_price_amount",
    "start_pipeline_run",
    "validate_listing",
    "validate_listing_batch",
]
