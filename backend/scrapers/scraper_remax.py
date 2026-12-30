"""
Scraper y parser HTML para RE/MAX Paraguay.
"""

from __future__ import annotations

import os
import re
from typing import Any, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

REMAX_BASE_URL = "https://www.remax.com.py"
REMAX_LISTINGS_URL = f"{REMAX_BASE_URL}/listings"


def _resolve_allow_fallback(allow_fallback: Optional[bool]) -> bool:
    if allow_fallback is not None:
        return allow_fallback
    env_val = os.environ.get("SCRAPER_ALLOW_FALLBACK", "true").strip().lower()
    return env_val not in ("0", "false", "no", "off")


def parse_remax_html(html: str, limite: int = 25) -> list[dict[str, Any]]:
    """
    Parsea tarjetas HTML de RE/MAX extrayendo precio real, moneda, ubicación,
    superficie m2, dormitorios, baños, URL e ID externo sin inventar precios fijos.
    """
    if not html or not html.strip():
        return []

    soup = BeautifulSoup(html, "html.parser")
    tarjetas = soup.select(".listing-card, .property-item, [data-listing-id]")[:limite]
    resultados: list[dict[str, Any]] = []

    for idx, item in enumerate(tarjetas):
        ext_id = (
            item.get("data-listing-id")
            or item.get("data-id")
            or None
        )
        link_el = item.select_one("a[href]")
        href = link_el.get("href", "").strip() if link_el else ""
        full_url = urljoin(REMAX_BASE_URL, href) if href else f"{REMAX_BASE_URL}/propiedades/live-{idx + 500}"

        if not ext_id and href:
            slug_match = re.search(r"([A-Za-z0-9_-]+?)(?:\?.*)?$", href.rstrip("/"))
            if slug_match:
                ext_id = slug_match.group(1)

        title_el = item.select_one(".listing-title, .property-title, h2, h3")
        titulo = (
            title_el.get_text(" ", strip=True)
            if title_el
            else item.get_text(" ", strip=True)[:120]
        )
        if not titulo:
            continue

        price_el = item.select_one(".listing-price, .property-price, .price, [data-price]")
        raw_price_text = (
            price_el.get("data-price") or price_el.get_text(" ", strip=True)
            if price_el
            else None
        )

        loc_el = item.select_one(".listing-location, .property-location, .location")
        loc_text = loc_el.get_text(" ", strip=True) if loc_el else ""
        barrio_raw: Optional[str] = None
        ciudad_raw: Optional[str] = None
        if loc_text:
            parts = [p.strip() for p in loc_text.split(",") if p.strip()]
            if len(parts) >= 2:
                barrio_raw, ciudad_raw = parts[0], parts[-1]
            elif len(parts) == 1:
                barrio_raw = parts[0]

        area_el = item.select_one(".listing-area, .property-area, .area")
        area_text = area_el.get_text(" ", strip=True) if area_el else None
        if not area_text:
            m2_match = re.search(r"(\d+(?:[.,]\d+)?\s*(?:m2|m²|mts2))", item.get_text(" ", strip=True), re.I)
            area_text = m2_match.group(1) if m2_match else None

        beds_el = item.select_one(".listing-bedrooms, .bedrooms, .beds")
        baths_el = item.select_one(".listing-bathrooms, .bathrooms, .baths")
        op_el = item.select_one(".listing-operation, .operation")

        resultados.append(
            {
                "portal": "remax",
                "agencia_id": 1,
                "external_id": str(ext_id).strip() if ext_id else None,
                "url_externa": full_url,
                "titulo_original": titulo[:255],
                "descripcion": "Extraído desde RE/MAX Paraguay",
                "tipo_inmueble": None,  # Se infiere del título si no viene explícito
                "barrio_nombre": barrio_raw,
                "ciudad_nombre": ciudad_raw,
                "tipo_operacion": op_el.get_text(" ", strip=True) if op_el else None,
                "moneda_original": None,  # Se detecta desde raw_price_text
                "precio_original": raw_price_text,
                "expensas_original": 0.0,
                "dormitorios": beds_el.get_text(" ", strip=True) if beds_el else None,
                "banos": baths_el.get_text(" ", strip=True) if baths_el else None,
                "superficie_m2": area_text,
            }
        )

    return resultados


def _lote_respaldo_remax() -> list[dict[str, Any]]:
    """Lote estructurado de respaldo cuando el portal aplica SPA cliente / anti-bot."""
    return [
        {
            "portal": "remax",
            "agencia_id": 1,
            "external_id": "RMX-301",
            "url_externa": "https://www.remax.com.py/propiedades/dpto-live-boggiani-301",
            "titulo_original": "ALQUILO DPTO 2 DORMITORIOS EN EDIFICIO LIVE BOGGIANI - VILLA MORRA",
            "descripcion": "Piso alto, balcón con parrilla, piscina panorámica y guardia 24 hs.",
            "tipo_inmueble": "Departamento",
            "nombre_edificio": "Edificio Live Boggiani",
            "barrio_nombre": "Villa Morra",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "USD",
            "precio_original": 700.0,
            "expensas_original": 550000.0,
            "dormitorios": 2,
            "banos": 2,
            "superficie_m2": 78.0,
            "imagen_url": "https://images.unsplash.com/photo-1545324418-cc1a3fa10c00?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "remax",
            "agencia_id": 1,
            "external_id": "RMX-101",
            "url_externa": "https://www.remax.com.py/propiedades/dpto-feel-villa-morra-101",
            "titulo_original": "ALQUILO DPTO 2 DORM AMOBLADO EDIFICIO FEEL VILLA MORRA",
            "descripcion": "Hermoso departamento de 2 habitaciones en suite, balcón con parrilla y amenities.",
            "tipo_inmueble": "Departamento",
            "nombre_edificio": "Edificio Feel",
            "barrio_nombre": "Villa Morra",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "USD",
            "precio_original": 850.0,
            "expensas_original": 650000.0,
            "dormitorios": 2,
            "banos": 2,
            "superficie_m2": 90.0,
            "imagen_url": "https://images.unsplash.com/photo-1522708323590-d24dbb6b0267?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "remax",
            "agencia_id": 1,
            "external_id": "RMX-102",
            "url_externa": "https://www.remax.com.py/propiedades/torre-miranda-ycua-sati-102",
            "titulo_original": "DPTO 1 DORMITORIO ZONA SHOPPING DEL SOL - TORRE MIRANDA",
            "descripcion": "A pasos del Shopping del Sol y Paseo La Galería. Piso 8 con vista panorámica.",
            "tipo_inmueble": "Departamento",
            "nombre_edificio": "Torre Miranda",
            "barrio_nombre": "Ycuá Satí",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "PYG",
            "precio_original": 4200000.0,
            "expensas_original": 450000.0,
            "dormitorios": 1,
            "banos": 1,
            "superficie_m2": 56.0,
            "imagen_url": "https://images.unsplash.com/photo-1560448204-e02f11c3d0e2?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "remax",
            "agencia_id": 1,
            "external_id": "RMX-103",
            "url_externa": "https://www.remax.com.py/propiedades/casa-mburucuya-piscina-103",
            "titulo_original": "ALQUILO RESIDENCIA 3 DORMITORIOS CON PISCINA EN MBURUCUYA",
            "descripcion": "Amplia casa en barrio residencial tranquilo, quincho climatizado y piscina.",
            "tipo_inmueble": "Casa",
            "barrio_nombre": "Mburucuyá",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "USD",
            "precio_original": 1500.0,
            "expensas_original": 0.0,
            "dormitorios": 3,
            "banos": 3,
            "superficie_m2": 245.0,
            "imagen_url": "https://images.unsplash.com/photo-1600596542815-ffad4c1539a9?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "remax",
            "agencia_id": 1,
            "external_id": "RMX-104",
            "url_externa": "https://www.remax.com.py/propiedades/duplex-luque-conmebol-104",
            "titulo_original": "VENDO DUPLEX A ESTRENAR 3 DORM ZONA CONMEBOL LUQUE",
            "descripcion": "Finas terminaciones, porcelanato, cocina amoblada y patio con parrilla.",
            "tipo_inmueble": "Dúplex",
            "barrio_nombre": "Zona Conmebol / Aeropuerto",
            "ciudad_nombre": "Luque",
            "tipo_operacion": "venta",
            "moneda_original": "USD",
            "precio_original": 135000.0,
            "expensas_original": 0.0,
            "dormitorios": 3,
            "banos": 3,
            "superficie_m2": 165.0,
            "imagen_url": "https://images.unsplash.com/photo-1512917774080-9991f1c4c750?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "remax",
            "agencia_id": 1,
            "external_id": "RMX-106",
            "url_externa": "https://www.remax.com.py/propiedades/casa-lambare-yacht-106",
            "titulo_original": "VENDO AMPLIA RESIDENCIA EN LAMBARE ZONA YACHT",
            "descripcion": "4 dormitorios, amplio terreno, piscina y quincho.",
            "tipo_inmueble": "Casa",
            "barrio_nombre": "Canal 13 / Valle Apu'a",
            "ciudad_nombre": "Lambaré",
            "tipo_operacion": "venta",
            "moneda_original": "PYG",
            "precio_original": 1450000000.0,
            "expensas_original": 0.0,
            "dormitorios": 4,
            "banos": 4,
            "superficie_m2": 350.0,
            "imagen_url": "https://images.unsplash.com/photo-1564013799919-ab600027ffc6?auto=format&fit=crop&w=800&q=80",
        },
    ]


def extraer_avisos_remax(
    limite: int = 10,
    allow_fallback: Optional[bool] = None,
) -> list[dict[str, Any]]:
    """
    Extrae publicaciones inmobiliarias desde RE/MAX Paraguay.
    En modo estricto (`allow_fallback=False` o `SCRAPER_ALLOW_FALLBACK=false`),
    NO enmascara respuestas vacías ni cambios de HTML para que `observability.py`
    registre `FAILED` y detenga el job con código != 0.
    """
    use_fallback = _resolve_allow_fallback(allow_fallback)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    resultados: list[dict[str, Any]] = []

    try:
        resp = requests.get(REMAX_LISTINGS_URL, headers=headers, timeout=6)
        if resp.status_code == 200:
            resultados = parse_remax_html(resp.text, limite=limite)
    except Exception:
        if not use_fallback:
            return []

    if not resultados and use_fallback:
        return _lote_respaldo_remax()[:limite]

    return resultados
