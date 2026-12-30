"""
Contratos de datos estrictos con Pydantic v2 para validación previa a Supabase.
Si un anuncio incumple las reglas de negocio, se envía a cuarentena (`raw_rejected`)
con el motivo exacto sin abortar el batch completo.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable, Literal, Optional
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from data_pipeline.deduplicator import canonicalize_url, generate_listing_hash
from data_pipeline.normalizer import normalize_raw_listing

# Rangos plausibles del mercado inmobiliario de Paraguay para evitar confusión USD <-> PYG
PRICE_BOUNDS: dict[tuple[str, str], tuple[float, float]] = {
    ("PYG", "alquiler"): (300_000.0, 250_000_000.0),
    ("PYG", "venta"): (15_000_000.0, 150_000_000_000.0),
    ("PYG", "default"): (300_000.0, 150_000_000_000.0),
    ("USD", "alquiler"): (50.0, 50_000.0),
    ("USD", "venta"): (2_000.0, 25_000_000.0),
    ("USD", "default"): (50.0, 25_000_000.0),
}

MAX_AREA_M2 = 100_000.0


class ListingContract(BaseModel):
    """Contrato validado de anuncio inmobiliario listo para `listings_current`."""

    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    listing_hash: Optional[str] = None
    portal: str = Field(..., min_length=1)
    external_id: Optional[str] = None
    url: str = Field(..., min_length=8)
    title: Optional[str] = None
    property_type: Optional[str] = None
    operation_type: Optional[Literal["alquiler", "venta"]] = None
    city: Optional[str] = None
    neighborhood: Optional[str] = None
    currency: Literal["PYG", "USD"]
    price: float = Field(..., gt=0)
    area_m2: Optional[float] = Field(default=None)
    bedrooms: Optional[int] = Field(default=None, ge=0, le=50)
    bathrooms: Optional[int] = Field(default=None, ge=0, le=50)

    @field_validator("portal")
    @classmethod
    def _validate_portal(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not cleaned:
            raise ValueError("El campo 'portal' no puede estar vacío.")
        return cleaned

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme.lower() not in ("http", "https") or not parts.netloc or "." not in parts.netloc:
            raise ValueError(f"URL inválida: '{value}'. Se requiere esquema http(s) y dominio válido.")
        return canonicalize_url(value)

    @field_validator("area_m2")
    @classmethod
    def _validate_area(cls, value: Optional[float]) -> Optional[float]:
        if value is None:
            return None
        if value <= 0 or value >= MAX_AREA_M2:
            raise ValueError(
                f"area_m2 fuera de rango plausible ({value}): debe ser > 0 y < {int(MAX_AREA_M2)}."
            )
        return round(float(value), 2)

    @model_validator(mode="after")
    def _validate_plausible_price_and_location(self) -> "ListingContract":
        if not self.city and not self.neighborhood:
            raise ValueError("Debe especificarse al menos 'city' o 'neighborhood' normalizado.")

        op_key = self.operation_type or "default"
        min_price, max_price = PRICE_BOUNDS[(self.currency, op_key)]
        if not (min_price <= self.price <= max_price):
            raise ValueError(
                f"Precio {self.price:,.2f} {self.currency} fuera de rango plausible "
                f"[{min_price:,.0f}, {max_price:,.0f}] para operación '{op_key}' "
                f"(posible confusión de moneda PYG/USD o error de carga)."
            )

        self.price = round(float(self.price), 2)
        if not self.listing_hash:
            self.listing_hash = generate_listing_hash(
                portal=self.portal,
                external_id=self.external_id,
                url=self.url,
                city=self.city,
                neighborhood=self.neighborhood,
            )
        return self


class RejectedListing(BaseModel):
    """Representa un anuncio rechazado listo para persistirse en `raw_rejected`."""

    portal: str
    raw_payload: dict[str, Any]
    rejection_reason: str


@dataclass
class BatchValidationResult:
    valid: list[ListingContract]
    rejected: list[RejectedListing]


def _make_json_safe(payload: Any) -> dict[str, Any]:
    """Garantiza que `raw_payload` sea serializable como JSONB sin fallar."""
    if not isinstance(payload, dict):
        return {"raw_value": str(payload)}
    try:
        return json.loads(json.dumps(payload, default=str, ensure_ascii=False))
    except Exception:
        return {str(k): str(v) for k, v in payload.items()}


def _format_validation_error(exc: ValidationError) -> str:
    reasons: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()) if part != "__root__")
        msg = err.get("msg", "Error de validación")
        reasons.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(reasons)


def validate_listing(raw: dict[str, Any], default_portal: Optional[str] = None) -> ListingContract:
    """Normaliza y valida un único anuncio crudo contra `ListingContract`."""
    normalized = normalize_raw_listing(raw, default_portal=default_portal)
    return ListingContract.model_validate(normalized)


def validate_listing_batch(
    raw_listings: Iterable[dict[str, Any]],
    default_portal: Optional[str] = None,
) -> BatchValidationResult:
    """
    Valida un lote de anuncios sin abortar ante registros corruptos.
    Separa los válidos (`ListingContract`) de los rechazados (`RejectedListing`).
    """
    valid_items: list[ListingContract] = []
    rejected_items: list[RejectedListing] = []
    seen_hashes: dict[str, int] = {}

    for raw in raw_listings:
        safe_payload = _make_json_safe(raw)
        fallback_portal = (
            str(safe_payload.get("portal") or default_portal or "unknown").strip().lower() or "unknown"
        )
        try:
            contract = validate_listing(safe_payload, default_portal=default_portal)
            assert contract.listing_hash is not None
            # Deduplicación intra-batch: conserva la última versión válida del mismo hash
            if contract.listing_hash in seen_hashes:
                valid_items[seen_hashes[contract.listing_hash]] = contract
            else:
                seen_hashes[contract.listing_hash] = len(valid_items)
                valid_items.append(contract)
        except ValidationError as exc:
            normalized_portal = normalize_raw_listing(safe_payload, default_portal=default_portal).get("portal")
            rejected_items.append(
                RejectedListing(
                    portal=normalized_portal or fallback_portal,
                    raw_payload=safe_payload,
                    rejection_reason=_format_validation_error(exc),
                )
            )
        except Exception as exc:
            rejected_items.append(
                RejectedListing(
                    portal=fallback_portal,
                    raw_payload=safe_payload,
                    rejection_reason=f"unexpected_validation_error: {exc}",
                )
            )

    return BatchValidationResult(valid=valid_items, rejected=rejected_items)
