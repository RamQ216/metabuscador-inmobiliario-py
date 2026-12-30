"""Tests de contratos Pydantic y envío a cuarentena de datos inválidos."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from data_pipeline.contracts import validate_listing, validate_listing_batch

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _valid_base_payload() -> dict:
    return {
        "portal": "remax",
        "external_id": "RMX-500",
        "url": "https://www.remax.com.py/propiedades/dpto-villa-morra-500",
        "title": "Departamento 2 Dormitorios en Villa Morra",
        "property_type": "Departamento",
        "operation_type": "alquiler",
        "city": "Asunción",
        "neighborhood": "Villa Morra",
        "currency": "USD",
        "price": 750.0,
        "area_m2": 82.0,
        "bedrooms": 2,
        "bathrooms": 2,
    }


def test_valid_listing_passes_contract_and_sets_hash():
    contract = validate_listing(_valid_base_payload())
    assert contract.portal == "remax"
    assert contract.currency == "USD"
    assert contract.price == 750.0
    assert contract.area_m2 == 82.0
    assert contract.listing_hash is not None
    assert len(contract.listing_hash) == 64


def test_optional_area_m2_is_allowed_when_none():
    payload = _valid_base_payload()
    payload["area_m2"] = None
    contract = validate_listing(payload)
    assert contract.area_m2 is None


@pytest.mark.parametrize(
    ("mutator", "expected_substring"),
    [
        (lambda d: d.update({"currency": "EUR"}), "currency"),
        (lambda d: d.update({"currency": None, "price": 750}), "currency"),
        (lambda d: d.update({"price": 0}), "price"),
        (lambda d: d.update({"price": -150}), "price"),
        # Confusión PYG etiquetado como USD en alquiler (5.500.000 USD/mes)
        (lambda d: d.update({"currency": "USD", "operation_type": "alquiler", "price": 5_500_000}), "rango plausible"),
        # Confusión USD etiquetado como PYG en alquiler (750 Gs./mes)
        (lambda d: d.update({"currency": "PYG", "operation_type": "alquiler", "price": 750}), "rango plausible"),
        # Confusión USD etiquetado como PYG en venta (135.000 Gs. total)
        (lambda d: d.update({"currency": "PYG", "operation_type": "venta", "price": 135_000}), "rango plausible"),
        (lambda d: d.update({"area_m2": 0}), "area_m2"),
        (lambda d: d.update({"area_m2": -10}), "area_m2"),
        (lambda d: d.update({"area_m2": 100_000}), "area_m2"),
        (lambda d: d.update({"url": "ftp://url-invalida"}), "URL inválida"),
        (lambda d: d.update({"city": None, "neighborhood": None}), "city"),
    ],
)
def test_invalid_listings_are_rejected(mutator, expected_substring):
    payload = _valid_base_payload()
    mutator(payload)
    with pytest.raises(ValidationError) as exc_info:
        validate_listing(payload)
    assert expected_substring.lower() in str(exc_info.value).lower()


def test_batch_validation_quarantines_corrupt_without_aborting_valid():
    payloads = json.loads((FIXTURES_DIR / "sample_payloads.json").read_text(encoding="utf-8"))
    result = validate_listing_batch(payloads)

    assert len(result.valid) == 2
    assert len(result.rejected) == 2

    rejection_reasons = " | ".join(r.rejection_reason for r in result.rejected)
    assert "rango plausible" in rejection_reasons
    assert "price" in rejection_reasons
