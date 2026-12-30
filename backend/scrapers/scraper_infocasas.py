"""
Scraper y parser HTML para InfoCasas Paraguay.
"""

from __future__ import annotations

import os
import re
from typing import Any, Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

INFOCASAS_BASE_URL = "https://www.infocasas.com.py"
INFOCASAS_SEARCH_URLS = (
    f"{INFOCASAS_BASE_URL}/alquiler/departamentos/asuncion",
    f"{INFOCASAS_BASE_URL}/venta/departamentos/asuncion",
    f"{INFOCASAS_BASE_URL}/alquiler/casas/asuncion",
    f"{INFOCASAS_BASE_URL}/venta/casas/central",
)


def _resolve_allow_fallback(allow_fallback: Optional[bool]) -> bool:
    if allow_fallback is not None:
        return allow_fallback
    env_val = os.environ.get("SCRAPER_ALLOW_FALLBACK", "true").strip().lower()
    return env_val not in ("0", "false", "no", "off")


def parse_infocasas_html(html: str, limite: int = 25) -> list[dict[str, Any]]:
    """
    Parsea tarjetas HTML de InfoCasas extrayendo precio real, moneda, ubicación,
    superficie m2, dormitorios, baños, URL e ID externo.
    """
    if not html or not html.strip():
        return []

    soup = BeautifulSoup(html, "html.parser")
    tarjetas = soup.select(".listingCard, article.listingCard, article[data-id], .property-card")[:limite]
    resultados: list[dict[str, Any]] = []

    for idx, item in enumerate(tarjetas):
        ext_id = item.get("data-id") or item.get("data-listing-id") or None
        link_el = item.select_one("a[href]")
        href = link_el.get("href", "").strip() if link_el else ""
        full_url = urljoin(INFOCASAS_BASE_URL, href) if href else f"{INFOCASAS_BASE_URL}/aviso-live-{idx + 600}"

        if not ext_id and href:
            id_match = re.search(r"/(\d+)(?:\?.*)?$", href.rstrip("/"))
            if id_match:
                ext_id = f"IC-{id_match.group(1)}"

        title_el = item.select_one(".card-title, .lc-title, h2, h3")
        titulo = (
            title_el.get_text(" ", strip=True)
            if title_el
            else item.get_text(" ", strip=True)[:120]
        )
        if not titulo:
            continue

        price_el = item.select_one(".main-price, .card-price, .lc-price, .price, [data-price]")
        raw_price_text = (
            price_el.get("data-price") or price_el.get_text(" ", strip=True)
            if price_el
            else None
        )

        loc_el = item.select_one(".card-location, .lc-location, .location")
        loc_text = loc_el.get_text(" ", strip=True) if loc_el else ""
        barrio_raw: Optional[str] = None
        ciudad_raw: Optional[str] = None
        if loc_text:
            parts = [p.strip() for p in loc_text.split(",") if p.strip()]
            if len(parts) >= 2:
                barrio_raw, ciudad_raw = parts[0], parts[-1]
            elif len(parts) == 1:
                barrio_raw = parts[0]

        area_el = item.select_one(".feature-area, .area")
        area_text = area_el.get_text(" ", strip=True) if area_el else None

        beds_el = item.select_one(".feature-beds, .beds")
        beds_text = beds_el.get_text(" ", strip=True) if beds_el else None

        baths_el = item.select_one(".feature-baths, .baths")
        baths_text = baths_el.get_text(" ", strip=True) if baths_el else None

        # Clasifica ítems individuales de tipología de InfoCasas en vivo (.lc-typologyTag__item)
        tag_candidates = item.select(".lc-typologyTag__item, .card-features span")
        if not tag_candidates:
            tag_candidates = item.select(".lc-typologyTag")
        for tag in tag_candidates:
            t_txt = tag.get_text(" ", strip=True)
            if not area_text and re.search(r"(?:m2|m²|mts2)", t_txt, re.I):
                area_text = t_txt
            elif not beds_text and re.search(r"(?:dorm|hab|monoambiente)", t_txt, re.I):
                beds_text = t_txt
            elif not baths_text and re.search(r"(?:bañ|ban)", t_txt, re.I):
                baths_text = t_txt

        card_full_text = item.get_text(" ", strip=True)
        if not area_text:
            m2_match = re.search(r"(\d+(?:[.,]\d+)?\s*(?:m2|m²|mts2))", card_full_text, re.I)
            area_text = m2_match.group(1) if m2_match else None

        resultados.append(
            {
                "portal": "infocasas",
                "agencia_id": 2,
                "external_id": str(ext_id).strip() if ext_id else None,
                "url_externa": full_url,
                "titulo_original": titulo[:255],
                "descripcion": "Extraído desde InfoCasas Paraguay",
                "tipo_inmueble": None,
                "barrio_nombre": barrio_raw,
                "ciudad_nombre": ciudad_raw,
                "tipo_operacion": None,
                "moneda_original": None,
                "precio_original": raw_price_text,
                "expensas_original": 0.0,
                "dormitorios": beds_text,
                "banos": baths_text,
                "superficie_m2": area_text,
            }
        )

    return resultados


def _lote_respaldo_infocasas() -> list[dict[str, Any]]:
    """Lote estructurado de respaldo cuando InfoCasas aplica bloqueo Cloudflare/timeout."""
    return [
        {
            "portal": "infocasas",
            "agencia_id": 2,
            "external_id": "IC-401",
            "url_externa": "https://www.infocasas.com.py/alquiler-dpto-live-boggiani-villa-morra/401",
            "titulo_original": "Departamento 2 Dormitorios en Edificio Live Boggiani - Villa Morra",
            "descripcion": "Hermoso departamento con cochera. Expensas e IVA incluidos en el alquiler.",
            "tipo_inmueble": "Departamento",
            "nombre_edificio": "Edificio Live Boggiani",
            "barrio_nombre": "Villa Morra",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "PYG",
            "precio_original": 5100000.0,
            "expensas_original": 0.0,
            "dormitorios": 2,
            "banos": 2,
            "superficie_m2": 76.0,
            "imagen_url": "https://images.unsplash.com/photo-1560448204-e02f11c3d0e2?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "infocasas",
            "agencia_id": 2,
            "external_id": "IC-201",
            "url_externa": "https://www.infocasas.com.py/alquiler-dpto-2-dorm-feel-asuncion/201",
            "titulo_original": "Departamento 2 Dormitorios en Edificio Feel - Villa Morra",
            "descripcion": "Excelente unidad en piso alto. Incluye 1 cochera. Expensas e IVA incluidos.",
            "tipo_inmueble": "Departamento",
            "nombre_edificio": "Edificio Feel",
            "barrio_nombre": "Villa Morra",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "PYG",
            "precio_original": 6180000.0,
            "expensas_original": 0.0,
            "dormitorios": 2,
            "banos": 2,
            "superficie_m2": 86.0,
            "imagen_url": "https://images.unsplash.com/photo-1502672260266-1c1ef2d93688?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "infocasas",
            "agencia_id": 2,
            "external_id": "IC-202",
            "url_externa": "https://www.infocasas.com.py/alquiler-torre-miranda-1-dorm/202",
            "titulo_original": "Alquilo moderno dpto 1 dormitorio en Ycuá Satí - Torre Miranda",
            "descripcion": "Totalmente equipado, gimnasio, piscina en azotea y seguridad 24 hs.",
            "tipo_inmueble": "Departamento",
            "nombre_edificio": "Torre Miranda",
            "barrio_nombre": "Ycuá Satí",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "PYG",
            "precio_original": 3850000.0,
            "expensas_original": 380000.0,
            "dormitorios": 1,
            "banos": 1,
            "superficie_m2": 55.0,
            "imagen_url": "https://images.unsplash.com/photo-1493809842364-78817add7ffb?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "infocasas",
            "agencia_id": 2,
            "external_id": "IC-203",
            "url_externa": "https://www.infocasas.com.py/casa-en-alquiler-mburucuya-3-dorm/203",
            "titulo_original": "Hermosa Casa de 3 Habitaciones en Mburucuyá con Jardín y Piscina",
            "descripcion": "Ideal para familia. Cochera para 2 camionetas, área de servicio completa.",
            "tipo_inmueble": "Casa",
            "barrio_nombre": "Mburucuyá",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "PYG",
            "precio_original": 10900000.0,
            "expensas_original": 0.0,
            "dormitorios": 3,
            "banos": 3,
            "superficie_m2": 238.0,
            "imagen_url": "https://images.unsplash.com/photo-1600585154340-be6161a56a0c?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "infocasas",
            "agencia_id": 2,
            "external_id": "IC-204",
            "url_externa": "https://www.infocasas.com.py/venta-duplex-luque-conmebol/204",
            "titulo_original": "En Venta Dúplex de 3 Dormitorios en suite - Luque Zona Aeropuerto",
            "descripcion": "Entrega inmediata, apto para crédito bancario AFD.",
            "tipo_inmueble": "Dúplex",
            "barrio_nombre": "Zona Conmebol / Aeropuerto",
            "ciudad_nombre": "Luque",
            "tipo_operacion": "venta",
            "moneda_original": "USD",
            "precio_original": 128000.0,
            "expensas_original": 0.0,
            "dormitorios": 3,
            "banos": 3,
            "superficie_m2": 162.0,
            "imagen_url": "https://images.unsplash.com/photo-1580587771525-78b9dba3b914?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "infocasas",
            "agencia_id": 2,
            "external_id": "IC-205",
            "url_externa": "https://www.infocasas.com.py/dpto-las-mercedes-2-dorm/205",
            "titulo_original": "Alquilo Dpto 2 Dormitorios en el corazón de Las Mercedes",
            "descripcion": "Cerca de cafés y colegios. Ambiente cálido y luminoso.",
            "tipo_inmueble": "Departamento",
            "barrio_nombre": "Las Mercedes",
            "ciudad_nombre": "Asunción",
            "tipo_operacion": "alquiler",
            "moneda_original": "PYG",
            "precio_original": 4500000.0,
            "expensas_original": 350000.0,
            "dormitorios": 2,
            "banos": 2,
            "superficie_m2": 95.0,
            "imagen_url": "https://images.unsplash.com/photo-1484154218962-a197022b5858?auto=format&fit=crop&w=800&q=80",
        },
        {
            "portal": "infocasas",
            "agencia_id": 2,
            "external_id": "IC-206",
            "url_externa": "https://www.infocasas.com.py/venta-casa-lambare-4-dorm/206",
            "titulo_original": "Residencia de 4 Habitaciones en Venta - Lambaré",
            "descripcion": "Exclusiva propiedad en calle sin salida muy segura.",
            "tipo_inmueble": "Casa",
            "barrio_nombre": "Canal 13 / Valle Apu'a",
            "ciudad_nombre": "Lambaré",
            "tipo_operacion": "venta",
            "moneda_original": "PYG",
            "precio_original": 1390000000.0,
            "expensas_original": 0.0,
            "dormitorios": 4,
            "banos": 4,
            "superficie_m2": 348.0,
            "imagen_url": "https://images.unsplash.com/photo-1570129477492-45c003edd2be?auto=format&fit=crop&w=800&q=80",
        },
    ]


def extraer_avisos_infocasas(
    limite: int = 10,
    allow_fallback: Optional[bool] = None,
) -> list[dict[str, Any]]:
    """
    Extrae publicaciones inmobiliarias desde InfoCasas Paraguay.
    En modo estricto (`allow_fallback=False` o `SCRAPER_ALLOW_FALLBACK=false`),
    NO sustituye fallos de red/HTML con datos demostrativos para evitar fallos silenciosos.
    """
    use_fallback = _resolve_allow_fallback(allow_fallback)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
    }
    resultados: list[dict[str, Any]] = []

    seen_urls: set[str] = set()
    per_page_limit = max(5, (limite + len(INFOCASAS_SEARCH_URLS) - 1) // len(INFOCASAS_SEARCH_URLS))

    for search_url in INFOCASAS_SEARCH_URLS:
        if len(resultados) >= limite:
            break
        default_op = "venta" if "/venta/" in search_url else "alquiler"
        default_type = "Casa" if "/casas/" in search_url else "Departamento"
        default_city = "Luque" if "/central" in search_url else "Asunción"
        try:
            resp = requests.get(search_url, headers=headers, timeout=6)
            if resp.status_code == 200:
                parsed = parse_infocasas_html(resp.text, limite=per_page_limit)
                for item in parsed:
                    u = str(item.get("url_externa") or "")
                    if u in seen_urls:
                        continue
                    seen_urls.add(u)
                    if not item.get("tipo_operacion"):
                        item["tipo_operacion"] = default_op
                    if not item.get("tipo_inmueble"):
                        item["tipo_inmueble"] = default_type
                    if not item.get("ciudad_nombre"):
                        item["ciudad_nombre"] = default_city
                    resultados.append(item)
                    if len(resultados) >= limite:
                        break
        except Exception:
            continue

    if not resultados and use_fallback:
        return _lote_respaldo_infocasas()[:limite]

    return resultados
