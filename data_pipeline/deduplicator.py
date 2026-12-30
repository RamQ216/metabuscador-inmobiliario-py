"""
Generación determinística y libre de colisiones de `listing_hash` (SHA-256).
"""

from __future__ import annotations

import hashlib
import re
from typing import Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

TRACKING_QUERY_PARAMS: frozenset[str] = frozenset(
    {
        "utm_source",
        "utm_medium",
        "utm_campaign",
        "utm_term",
        "utm_content",
        "fbclid",
        "gclid",
        "msclkid",
        "_gl",
        "_ga",
        "ref",
        "source",
    }
)


def canonicalize_url(url: str) -> str:
    """
    Normaliza una URL eliminando fragmentos (#), parámetros de tracking (utm_*, fbclid, etc.)
    y barras finales redundantes para garantizar estabilidad entre corridas nocturnas.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL vacía; no se puede canonicalizar.")

    parts = urlsplit(cleaned)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    path = re.sub(r"/+", "/", parts.path or "/")
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")

    filtered_query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS and not k.lower().startswith("utm_")
    ]
    filtered_query.sort()
    query_str = urlencode(filtered_query)

    return urlunsplit((scheme, netloc, path, query_str, ""))


def generate_listing_hash(
    portal: str,
    external_id: Optional[str] = None,
    url: Optional[str] = None,
    city: Optional[str] = None,
    neighborhood: Optional[str] = None,
) -> str:
    """
    Calcula SHA-256 hexadecimal (64 caracteres) estable para deduplicación de anuncios:
    1. Si `external_id` está disponible: SHA256(portal + external_id).
    2. Si no hay `external_id`: SHA256(portal + canonical_url [+ ubicación si el path es genérico]).
    """
    portal_norm = (portal or "").strip().lower()
    if not portal_norm:
        raise ValueError("`portal` es obligatorio para generar `listing_hash`.")

    ext_norm = (external_id or "").strip().lower()
    if ext_norm:
        fingerprint = f"{portal_norm}|id|{ext_norm}"
        return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()

    if not url or not str(url).strip():
        raise ValueError("Se requiere `external_id` o `url` para generar `listing_hash`.")

    canon_url = canonicalize_url(str(url))
    path = urlsplit(canon_url).path

    # Si la URL apunta a una raíz genérica sin slug propio, incorpora ubicación normalizada
    if path in ("", "/", "/listings", "/propiedades"):
        city_norm = (city or "").strip().lower()
        neigh_norm = (neighborhood or "").strip().lower()
        fingerprint = f"{portal_norm}|url|{canon_url}|loc|{city_norm}|{neigh_norm}"
    else:
        fingerprint = f"{portal_norm}|url|{canon_url}"

    return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()
