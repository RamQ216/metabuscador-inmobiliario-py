"""Tests unitarios de normalización de moneda (PYG vs USD), superficies m2 y zonas."""

import json
from pathlib import Path

import pytest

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

FIXTURES_DIR = Path(__file__).parent / "fixtures"


@pytest.mark.parametrize(
    ("raw_curr", "price_hint", "expected"),
    [
        ("PYG", None, "PYG"),
        ("Gs.", None, "PYG"),
        ("₲", None, "PYG"),
        ("guaraníes", None, "PYG"),
        ("USD", None, "USD"),
        ("U$S", None, "USD"),
        ("us$", None, "USD"),
        ("$", None, "USD"),
        (None, "Gs. 5.500.000", "PYG"),
        (None, "₲ 1.390.000.000", "PYG"),
        (None, "U$S 135.000", "USD"),
        (None, "USD 850", "USD"),
        (None, "U$S 3.900 + Gs. 3.600.000 GC", "USD"),
        (None, "Gs. 5.500.000 (USD 705)", "PYG"),
        ("EUR", None, "EUR"),
    ],
)
def test_normalize_currency_variants(raw_curr, price_hint, expected):
    assert normalize_currency(raw_curr, price_hint=price_hint) == expected


@pytest.mark.parametrize(
    ("raw_price", "expected"),
    [
        ("Gs. 5.500.000", 5_500_000.0),
        ("₲ 1.390.000.000", 1_390_000_000.0),
        ("U$S 135.000", 135_000.0),
        ("USD 850", 850.0),
        ("1.250,50", 1250.5),
        ("1,250.50", 1250.5),
        (700.0, 700.0),
        (0, 0.0),
        ("-500", -500.0),
        ("Precio a consultar", None),
    ],
)
def test_parse_price_amount(raw_price, expected):
    assert parse_price_amount(raw_price) == expected


@pytest.mark.parametrize(
    ("raw_area", "expected"),
    [
        ("82 m2", 82.0),
        ("86,5 m²", 86.5),
        ("1.200 mts2", 1200.0),
        ("1 Dorm 1 Baño 54 m²", 54.0),
        (78.0, 78.0),
        ("4 Dorms.", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_area_m2_never_concatenates_unit_digit(raw_area, expected):
    assert parse_area_m2(raw_area) == expected


def test_zone_and_type_canonicalization():
    assert normalize_neighborhood("  shopping del sol ") == "Ycuá Satí"
    assert normalize_neighborhood("ykua sati") == "Ycuá Satí"
    assert normalize_neighborhood("carmelitas") == "Las Lomas (Carmelitas)"
    assert normalize_city("asuncion") == "Asunción"
    assert normalize_city("lambare") == "Lambaré"
    # Inferencia automática de ciudad cuando solo llega barrio conocido
    assert normalize_city(None, neighborhood_hint="Zona Conmebol / Aeropuerto") == "Luque"
    assert normalize_city(None, neighborhood_hint="Villa Morra") == "Asunción"
    assert normalize_property_type("dpto") == "Departamento"
    assert normalize_property_type("Residencia") == "Casa"
    assert normalize_operation_type("Alquilo") == "alquiler"
    assert normalize_portal("RE/MAX Paraguay") == "remax"
    assert normalize_portal(None, agencia_id=2) == "infocasas"


def test_normalize_raw_listing_from_fixture_json():
    payloads = json.loads((FIXTURES_DIR / "sample_payloads.json").read_text(encoding="utf-8"))
    first = normalize_raw_listing(payloads[0])
    assert first["portal"] == "remax"
    assert first["currency"] == "USD"
    assert first["price"] == 850.0
    assert first["area_m2"] == 90.0
    assert first["bedrooms"] == 2
    assert first["city"] == "Asunción"
    assert first["neighborhood"] == "Villa Morra"
    assert first["property_type"] == "Departamento"
    assert first["operation_type"] == "alquiler"

    second = normalize_raw_listing(payloads[1])
    assert second["portal"] == "infocasas"
    assert second["currency"] == "PYG"
    assert second["price"] == 6_180_000.0
    assert second["area_m2"] == 86.5
    assert second["neighborhood"] == "Ycuá Satí"
    assert second["city"] == "Asunción"
