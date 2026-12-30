"""Tests de parseo HTML de los scrapers de RE/MAX e InfoCasas contra fixtures reales."""

from pathlib import Path

from data_pipeline.contracts import validate_listing_batch
from scrapers.scraper_infocasas import parse_infocasas_html
from scrapers.scraper_remax import parse_remax_html

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def test_parse_remax_html_extracts_valid_and_routes_zero_price_to_quarantine():
    html = (FIXTURES_DIR / "remax_sample.html").read_text(encoding="utf-8")
    raw_cards = parse_remax_html(html)
    assert len(raw_cards) == 3

    batch = validate_listing_batch(raw_cards, default_portal="remax")
    assert len(batch.valid) == 2
    assert len(batch.rejected) == 1

    first, second = batch.valid
    assert first.external_id == "RMX-8801"
    assert first.currency == "USD"
    assert first.price == 850.0
    assert first.area_m2 == 88.5
    assert first.neighborhood == "Villa Morra"
    assert first.city == "Asunción"
    assert first.operation_type == "alquiler"

    assert second.external_id == "RMX-8802"
    assert second.currency == "USD"
    assert second.price == 135_000.0
    assert second.area_m2 == 165.0
    assert second.city == "Luque"
    assert second.operation_type == "venta"

    # La tercera tarjeta tiene precio 'USD 0' -> rechazada en cuarentena
    assert batch.rejected[0].raw_payload["external_id"] == "RMX-CORRUPT-0"
    assert "price" in batch.rejected[0].rejection_reason.lower()


def test_parse_infocasas_html_extracts_pyg_prices_and_normalizes_synonyms():
    html = (FIXTURES_DIR / "infocasas_sample.html").read_text(encoding="utf-8")
    raw_cards = parse_infocasas_html(html)
    assert len(raw_cards) == 2

    batch = validate_listing_batch(raw_cards, default_portal="infocasas")
    assert len(batch.valid) == 2
    assert len(batch.rejected) == 0

    apt, house = batch.valid
    assert apt.external_id == "IC-401"
    assert apt.currency == "PYG"
    assert apt.price == 5_100_000.0
    assert apt.area_m2 == 76.0
    assert apt.neighborhood == "Ycuá Satí"
    assert apt.city == "Asunción"

    assert house.external_id == "IC-402"
    assert house.currency == "PYG"
    assert house.price == 1_390_000_000.0
    assert house.area_m2 == 348.0
    assert house.city == "Lambaré"
    assert house.operation_type == "venta"
