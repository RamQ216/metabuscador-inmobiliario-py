"""
Normalización de anuncios inmobiliarios crudos (moneda PYG/USD, precios, m2 y zonas).
"""

from __future__ import annotations

import re
import unicodedata
from decimal import Decimal
from typing import Any, Optional

PORTAL_BY_AGENCY_ID: dict[int, str] = {
    1: "remax",
    2: "infocasas",
}

PORTAL_ALIASES: dict[str, str] = {
    "remax": "remax",
    "re/max": "remax",
    "remax paraguay": "remax",
    "re/max paraguay": "remax",
    "infocasas": "infocasas",
    "infocasas paraguay": "infocasas",
    "infocasas.com.py": "infocasas",
}

CITY_CANONICAL: dict[str, str] = {
    "asuncion": "Asunción",
    "luque": "Luque",
    "san lorenzo": "San Lorenzo",
    "fernando de la mora": "Fernando de la Mora",
    "lambare": "Lambaré",
    "mariano roque alonso": "Mariano Roque Alonso",
    "villa elisa": "Villa Elisa",
    "nemby": "Ñemby",
    "capiata": "Capiatá",
    "limpio": "Limpio",
    "aregua": "Areguá",
    "san bernardino": "San Bernardino",
}

# Mapeo canónico de barrios frecuentes y su ciudad asociada en Gran Asunción
NEIGHBORHOOD_CANONICAL: dict[str, tuple[str, str]] = {
    "villa morra": ("Villa Morra", "Asunción"),
    "ycua sati": ("Ycuá Satí", "Asunción"),
    "ycua saty": ("Ycuá Satí", "Asunción"),
    "ykua sati": ("Ycuá Satí", "Asunción"),
    "shopping del sol": ("Ycuá Satí", "Asunción"),
    "loma pyta": ("Loma Pytá", "Asunción"),
    "las lomas": ("Las Lomas (Carmelitas)", "Asunción"),
    "carmelitas": ("Las Lomas (Carmelitas)", "Asunción"),
    "las lomas carmelitas": ("Las Lomas (Carmelitas)", "Asunción"),
    "mburucuya": ("Mburucuyá", "Asunción"),
    "recoleta": ("Recoleta", "Asunción"),
    "las mercedes": ("Las Mercedes", "Asunción"),
    "manora": ("Manorá", "Asunción"),
    "herrera": ("Herrera", "Asunción"),
    "los laureles": ("Los Laureles", "Asunción"),
    "san cristobal": ("San Cristóbal", "Asunción"),
    "trinidad": ("Santisima Trinidad", "Asunción"),
    "santisima trinidad": ("Santisima Trinidad", "Asunción"),
    "centro": ("Centro", "Asunción"),
    "sajonia": ("Sajonia", "Asunción"),
    "cuarto barrio": ("Cuarto Barrio", "Luque"),
    "zona conmebol": ("Zona Conmebol / Aeropuerto", "Luque"),
    "zona conmebol aeropuerto": ("Zona Conmebol / Aeropuerto", "Luque"),
    "conmebol": ("Zona Conmebol / Aeropuerto", "Luque"),
    "aeropuerto": ("Zona Conmebol / Aeropuerto", "Luque"),
    "zona norte": ("Zona Norte", "Fernando de la Mora"),
    "zona sur": ("Zona Sur", "Fernando de la Mora"),
    "canal 13": ("Canal 13 / Valle Apu'a", "Lambaré"),
    "valle apua": ("Canal 13 / Valle Apu'a", "Lambaré"),
    "canal 13 valle apua": ("Canal 13 / Valle Apu'a", "Lambaré"),
    "yacht": ("Canal 13 / Valle Apu'a", "Lambaré"),
    "zona yacht": ("Canal 13 / Valle Apu'a", "Lambaré"),
}

PROPERTY_TYPE_ALIASES: dict[str, str] = {
    "departamento": "Departamento",
    "departamentos": "Departamento",
    "dpto": "Departamento",
    "dpto.": "Departamento",
    "depto": "Departamento",
    "monoambiente": "Departamento",
    "penthouse": "Departamento",
    "casa": "Casa",
    "casas": "Casa",
    "residencia": "Casa",
    "chalet": "Casa",
    "quinta": "Casa",
    "duplex": "Dúplex",
    "dúplex": "Dúplex",
    "triplex": "Dúplex",
    "terreno": "Terreno",
    "lote": "Terreno",
    "oficina": "Comercial",
    "local": "Comercial",
    "local comercial": "Comercial",
}

OPERATION_ALIASES: dict[str, str] = {
    "alquiler": "alquiler",
    "alquilo": "alquiler",
    "arriendo": "alquiler",
    "renta": "alquiler",
    "rent": "alquiler",
    "venta": "venta",
    "vendo": "venta",
    "compra": "venta",
    "sale": "venta",
}


def _strip_accents_lower(value: str) -> str:
    nfd = unicodedata.normalize("NFD", value)
    no_accents = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", no_accents.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def _collapse_spaces(value: Optional[Any]) -> Optional[str]:
    if value is None:
        return None
    text = re.sub(r"\s+", " ", str(value)).strip()
    return text or None


def normalize_portal(raw_portal: Optional[Any], agencia_id: Optional[Any] = None) -> Optional[str]:
    """Normaliza el identificador del portal inmobiliario a minúsculas estables."""
    if raw_portal is not None:
        cleaned = _collapse_spaces(raw_portal)
        if cleaned:
            lowered = cleaned.lower()
            if lowered in PORTAL_ALIASES:
                return PORTAL_ALIASES[lowered]
            slug = re.sub(r"[^a-z0-9_-]", "", lowered.replace(" ", "_"))
            return slug or None

    if agencia_id is not None:
        try:
            return PORTAL_BY_AGENCY_ID.get(int(agencia_id))
        except (TypeError, ValueError):
            return None
    return None


def detect_currency_in_text(text: Optional[Any]) -> Optional[str]:
    """
    Detecta la moneda correspondiente al precio principal (la que aparece más a la
    izquierda en textos compuestos como 'U$S 3.900 + Gs. 3.600.000 GC').
    """
    if text is None:
        return None
    raw = str(text).strip()
    if not raw:
        return None

    pyg_match = re.search(r"(?i)(?:\bpyg\b|\bgs\.?(?=\s|\d|$)|₲|guaran[ií])", raw)
    usd_match = re.search(r"(?i)(?:\busd\b|u\$s|us\$|u\$d|d[oó]lar|(?:^|\s)\$\s*(?=\d))", raw)

    if pyg_match and usd_match:
        return "PYG" if pyg_match.start() <= usd_match.start() else "USD"
    if pyg_match:
        return "PYG"
    if usd_match:
        return "USD"
    return None


def normalize_currency(raw_currency: Optional[Any], price_hint: Optional[Any] = None) -> Optional[str]:
    """
    Normaliza moneda a 'PYG' o 'USD'.
    Si recibe una moneda no soportada (ej. 'EUR', 'ARS'), la conserva en mayúsculas
    para que el contrato Pydantic la rechace explícitamente con trazabilidad.
    """
    if raw_currency is not None:
        token = str(raw_currency).strip().upper()
        if token:
            if token in ("PYG", "GS", "GS.", "₲", "GUARANIES", "GUARANÍES", "G$"):
                return "PYG"
            if token in ("USD", "U$S", "US$", "U$D", "$", "DOLARES", "DÓLARES"):
                return "USD"
            return token

    return detect_currency_in_text(price_hint)


def _parse_localized_number(num_token: str) -> Optional[float]:
    """
    Convierte representaciones numéricas hispanas/anglosajonas a float:
    - '5.500.000' -> 5500000.0
    - '135.000'   -> 135000.0
    - '1.250,50'  -> 1250.50
    - '1,250.50'  -> 1250.50
    - '82,5'      -> 82.5
    - '750.0'     -> 750.0
    """
    token = num_token.strip().replace(" ", "")
    if not token:
        return None

    sign = ""
    if token[0] in "+-":
        sign = token[0]
        token = token[1:]

    if not token or not any(ch.isdigit() for ch in token):
        return None

    if "." in token and "," in token:
        if token.rfind(",") > token.rfind("."):
            # Formato 1.250,50
            normalized = token.replace(".", "").replace(",", ".")
        else:
            # Formato 1,250.50
            normalized = token.replace(",", "")
    elif "." in token:
        if re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+", token):
            normalized = token.replace(".", "")
        elif token.count(".") > 1:
            normalized = token.replace(".", "")
        else:
            normalized = token
    elif "," in token:
        if re.fullmatch(r"[1-9]\d{0,2}(?:,\d{3})+", token):
            normalized = token.replace(",", "")
        elif token.count(",") > 1:
            normalized = token.replace(",", "")
        else:
            normalized = token.replace(",", ".")
    else:
        normalized = token

    try:
        return float(f"{sign}{normalized}")
    except ValueError:
        return None


def parse_price_amount(raw_price: Optional[Any]) -> Optional[float]:
    """Extrae el valor numérico del precio sin alterar signos negativos ni ceros."""
    if raw_price is None or isinstance(raw_price, bool):
        return None
    if isinstance(raw_price, (int, float, Decimal)):
        return float(raw_price)

    text = str(raw_price).strip()
    if not text:
        return None

    # Elimina símbolos monetarios conocidos antes de extraer el número
    cleaned = re.sub(
        r"(?i)\b(?:pyg|usd|gs\.?|guaran[ií]es|d[oó]lares)\b|u\$s|us\$|u\$d|₲|\$",
        " ",
        text,
    )
    match = re.search(r"[+-]?\d[\d.,]*", cleaned)
    if not match:
        return None
    return _parse_localized_number(match.group(0))


def parse_area_m2(raw_area: Optional[Any]) -> Optional[float]:
    """
    Extrae superficie en m2 evitando concatenar el '2' de la unidad 'm2'/'m²'
    y descartando textos que corresponden a dormitorios o baños (ej. '4 Dorms.').
    Retorna None si el campo está ausente o vacío.
    """
    if raw_area is None or isinstance(raw_area, bool):
        return None
    if isinstance(raw_area, (int, float, Decimal)):
        return float(raw_area)

    text = str(raw_area).strip()
    if not text:
        return None

    has_area_unit = bool(re.search(r"(?i)(?:mts?2|m2|m²|metros?\s*cuadrados?)", text))
    if not has_area_unit and re.search(r"(?i)(?:dorm|hab|bañ|ban|cochera|garaje)", text):
        return None

    # Si incluye unidad explícita (ej. '1 Dorm 1 Baño 54 m²'), captura el número inmediatamente previo a m2/m²
    if has_area_unit:
        unit_match = re.search(
            r"(?i)([+-]?\d[\d.,]*)\s*(?:mts?2|m2|m²|metros?\s*cuadrados?)",
            text,
        )
        if unit_match:
            return _parse_localized_number(unit_match.group(1))

    # Remueve unidades de superficie antes de buscar dígitos
    without_units = re.sub(r"(?i)\b(?:mts?2|m2|metros?\s*cuadrados?)\b|m²", " ", text)
    match = re.search(r"[+-]?\d[\d.,]*", without_units)
    if not match:
        return None
    return _parse_localized_number(match.group(0))


def parse_optional_int(raw_val: Optional[Any]) -> Optional[int]:
    """Convierte conteos opcionales (dormitorios, baños) a entero."""
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, int):
        return raw_val
    if isinstance(raw_val, float):
        return int(raw_val)

    text = str(raw_val).strip()
    if not text:
        return None
    if "monoambiente" in text.lower():
        return 0

    match = re.search(r"[+-]?\d+", text)
    if not match:
        return None
    try:
        return int(match.group(0))
    except ValueError:
        return None


def normalize_neighborhood(raw_neighborhood: Optional[Any]) -> Optional[str]:
    """Normaliza nombre de barrio aplicando catálogo canónico y Title Case limpio."""
    cleaned = _collapse_spaces(raw_neighborhood)
    if not cleaned:
        return None

    # Limpia prefijos descriptivos de portales como 'Apartamento en Loma Pytá' o 'Casa en Villa Morra'
    cleaned = re.sub(
        r"(?i)^(?:apartamentos?|departamentos?|casas?|d[uú]plex|terrenos?|propiedad(?:es)?|oficinas?|locales?)\s+en\s+",
        "",
        cleaned,
    ).strip()
    if not cleaned:
        return None

    key = _strip_accents_lower(cleaned)
    if key in NEIGHBORHOOD_CANONICAL:
        return NEIGHBORHOOD_CANONICAL[key][0]

    for alias_key, (canonical_barrio, _) in NEIGHBORHOOD_CANONICAL.items():
        if len(alias_key) >= 5 and alias_key in key:
            return canonical_barrio

    return cleaned.title()


def normalize_city(raw_city: Optional[Any], neighborhood_hint: Optional[Any] = None) -> Optional[str]:
    """Normaliza ciudad o la infiere del barrio cuando pertenece a un municipio conocido."""
    cleaned = _collapse_spaces(raw_city)
    if cleaned:
        key = _strip_accents_lower(cleaned)
        if key in CITY_CANONICAL:
            return CITY_CANONICAL[key]
        return cleaned.title()

    if neighborhood_hint:
        n_key = _strip_accents_lower(str(neighborhood_hint))
        if n_key in NEIGHBORHOOD_CANONICAL:
            return NEIGHBORHOOD_CANONICAL[n_key][1]
        for alias_key, (_, canonical_city) in NEIGHBORHOOD_CANONICAL.items():
            if len(alias_key) >= 5 and alias_key in n_key:
                return canonical_city

    return None


def normalize_property_type(raw_type: Optional[Any], title_hint: Optional[Any] = None) -> Optional[str]:
    """Normaliza el tipo de inmueble ('Departamento', 'Casa', 'Dúplex', etc.)."""
    cleaned = _collapse_spaces(raw_type)
    if cleaned:
        key = _strip_accents_lower(cleaned)
        if key in PROPERTY_TYPE_ALIASES:
            return PROPERTY_TYPE_ALIASES[key]
        for alias_key, canonical in PROPERTY_TYPE_ALIASES.items():
            if alias_key in key:
                return canonical
        return cleaned.title()

    if title_hint:
        t_key = _strip_accents_lower(str(title_hint))
        for alias_key, canonical in PROPERTY_TYPE_ALIASES.items():
            if re.search(rf"\b{re.escape(alias_key)}\b", t_key):
                return canonical
    return None


def normalize_operation_type(
    raw_operation: Optional[Any],
    url_hint: Optional[Any] = None,
    title_hint: Optional[Any] = None,
) -> Optional[str]:
    """Normaliza el tipo de operación a 'alquiler' o 'venta'."""
    cleaned = _collapse_spaces(raw_operation)
    if cleaned:
        key = _strip_accents_lower(cleaned)
        if key in OPERATION_ALIASES:
            return OPERATION_ALIASES[key]
        for alias_key, canonical in OPERATION_ALIASES.items():
            if alias_key in key:
                return canonical
        return cleaned.lower()

    for hint in (url_hint, title_hint):
        if hint:
            h_key = _strip_accents_lower(str(hint))
            for alias_key, canonical in OPERATION_ALIASES.items():
                if re.search(rf"\b{re.escape(alias_key)}\b", h_key):
                    return canonical
    return None


def normalize_raw_listing(raw: dict[str, Any], default_portal: Optional[str] = None) -> dict[str, Any]:
    """
    Transforma un diccionario crudo (formato nuevo de pipeline o formato legado
    de los scrapers en 3FN) en una estructura normalizada lista para validación
    por `ListingContract`.
    """
    portal = normalize_portal(
        raw.get("portal") or default_portal,
        agencia_id=raw.get("agencia_id"),
    )
    url = _collapse_spaces(raw.get("url") or raw.get("url_externa"))
    title = _collapse_spaces(raw.get("title") or raw.get("titulo_original"))
    external_id = _collapse_spaces(raw.get("external_id"))

    raw_price_field = raw.get("price") if "price" in raw else raw.get("precio_original")
    raw_currency_field = raw.get("currency") if "currency" in raw else raw.get("moneda_original")

    currency = normalize_currency(raw_currency_field, price_hint=raw_price_field)
    price = parse_price_amount(raw_price_field)

    raw_area_field = raw.get("area_m2") if "area_m2" in raw else raw.get("superficie_m2")
    if raw_area_field is None and "superficie_reportada_m2" in raw:
        raw_area_field = raw.get("superficie_reportada_m2")
    area_m2 = parse_area_m2(raw_area_field)

    raw_neighborhood = raw.get("neighborhood") if "neighborhood" in raw else raw.get("barrio_nombre")
    neighborhood = normalize_neighborhood(raw_neighborhood)
    city = normalize_city(raw.get("city") or raw.get("ciudad_nombre"), neighborhood_hint=neighborhood or raw_neighborhood)

    property_type = normalize_property_type(
        raw.get("property_type") if "property_type" in raw else raw.get("tipo_inmueble"),
        title_hint=title,
    )
    operation_type = normalize_operation_type(
        raw.get("operation_type") if "operation_type" in raw else raw.get("tipo_operacion"),
        url_hint=url,
        title_hint=title,
    )

    bedrooms = parse_optional_int(raw.get("bedrooms") if "bedrooms" in raw else raw.get("dormitorios"))
    bathrooms = parse_optional_int(raw.get("bathrooms") if "bathrooms" in raw else raw.get("banos"))

    return {
        "portal": portal,
        "external_id": external_id,
        "url": url,
        "title": title,
        "property_type": property_type,
        "operation_type": operation_type,
        "city": city,
        "neighborhood": neighborhood,
        "currency": currency,
        "price": price,
        "area_m2": area_m2,
        "bedrooms": bedrooms,
        "bathrooms": bathrooms,
    }
