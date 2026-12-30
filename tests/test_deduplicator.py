"""Tests de estabilidad y ausencia de colisiones en `listing_hash`."""

import pytest

from data_pipeline.deduplicator import canonicalize_url, generate_listing_hash


def test_hash_is_stable_with_external_id_across_url_changes():
    h1 = generate_listing_hash(
        portal="REMAX",
        external_id="RMX-8801",
        url="https://www.remax.com.py/propiedades/dpto-8801",
    )
    h2 = generate_listing_hash(
        portal="  remax ",
        external_id="rmx-8801",
        url="https://www.remax.com.py/propiedades/titulo-actualizado-8801?utm_source=ig",
    )
    assert h1 == h2
    assert len(h1) == 64


def test_hash_fallback_to_url_ignores_tracking_params_fragments_and_trailing_slash():
    url_monday = "HTTPS://WWW.INFOCASAS.COM.PY/alquiler-dpto-villa-morra/401/?utm_source=fb&fbclid=abc123#fotos"
    url_tuesday = "https://www.infocasas.com.py/alquiler-dpto-villa-morra/401"

    assert canonicalize_url(url_monday) == canonicalize_url(url_tuesday)

    h_monday = generate_listing_hash(portal="infocasas", url=url_monday)
    h_tuesday = generate_listing_hash(portal="infocasas", url=url_tuesday)
    assert h_monday == h_tuesday


def test_different_portals_never_collide_on_same_external_id():
    h_remax = generate_listing_hash(portal="remax", external_id="401")
    h_infocasas = generate_listing_hash(portal="infocasas", external_id="401")
    assert h_remax != h_infocasas


def test_generic_url_incorporates_location_to_prevent_false_collision():
    h_vm = generate_listing_hash(
        portal="remax",
        url="https://www.remax.com.py/listings",
        city="Asunción",
        neighborhood="Villa Morra",
    )
    h_luque = generate_listing_hash(
        portal="remax",
        url="https://www.remax.com.py/listings",
        city="Luque",
        neighborhood="Cuarto Barrio",
    )
    assert h_vm != h_luque


def test_missing_portal_or_identifiers_raises_value_error():
    with pytest.raises(ValueError):
        generate_listing_hash(portal="", external_id="123")
    with pytest.raises(ValueError):
        generate_listing_hash(portal="remax", external_id=None, url="")
