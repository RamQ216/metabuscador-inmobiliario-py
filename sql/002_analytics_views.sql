-- =============================================================================
-- ARCHIVO: sql/002_analytics_views.sql
-- PROYECTO: metabuscador-inmobiliario-py (Capa Analítica SQL)
-- MOTOR: PostgreSQL 15+ / Supabase (con security_invoker = true para respetar RLS)
-- TIPO DE CAMBIO REFERENCIAL DOCUMENTADO: 1 USD = 7800.0 PYG (Tasa BCP base)
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. v_price_per_m2_by_zone
-- Mediana y promedio de precio/m2 agrupado por ciudad, barrio, tipo de propiedad,
-- operación y moneda original, más equivalente estandarizado en USD (TC = 7800).
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.v_price_per_m2_by_zone
WITH (security_invoker = true) AS
WITH base_m2 AS (
    SELECT
        COALESCE(city, 'Sin especificar') AS city,
        COALESCE(neighborhood, 'Sin especificar') AS neighborhood,
        COALESCE(property_type, 'Sin especificar') AS property_type,
        COALESCE(operation_type, 'Sin especificar') AS operation_type,
        currency,
        (price / area_m2) AS price_per_m2_native,
        CASE
            WHEN currency = 'USD' THEN (price / area_m2)
            ELSE (price / 7800.0) / area_m2
        END AS price_per_m2_usd_ref
    FROM public.listings_current
    WHERE is_active = TRUE
      AND area_m2 IS NOT NULL
      AND area_m2 > 0
      AND price > 0
)
SELECT
    city,
    neighborhood,
    property_type,
    operation_type,
    currency,
    COUNT(*)::INT AS listings_count,
    ROUND(AVG(price_per_m2_native)::NUMERIC, 2) AS avg_price_per_m2,
    ROUND(
        (PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY price_per_m2_native))::NUMERIC,
        2
    ) AS median_price_per_m2,
    ROUND(AVG(price_per_m2_usd_ref)::NUMERIC, 2) AS avg_price_per_m2_usd_ref,
    ROUND(
        (PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY price_per_m2_usd_ref))::NUMERIC,
        2
    ) AS median_price_per_m2_usd_ref,
    7800.0::NUMERIC(10, 2) AS reference_fx_pyg_per_usd
FROM base_m2
GROUP BY city, neighborhood, property_type, operation_type, currency;


-- -----------------------------------------------------------------------------
-- 2. v_days_on_market
-- Días en mercado (DOM) entre first_seen_at y last_seen_at + detección de
-- rebajas históricas de precio en listings_price_history.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.v_days_on_market
WITH (security_invoker = true) AS
WITH history_deltas AS (
    SELECT
        h.listing_hash,
        h.captured_at,
        h.currency,
        h.price,
        LAG(h.price) OVER (
            PARTITION BY h.listing_hash, h.currency
            ORDER BY h.captured_at ASC
        ) AS prev_price,
        FIRST_VALUE(h.price) OVER (
            PARTITION BY h.listing_hash, h.currency
            ORDER BY h.captured_at ASC
        ) AS initial_price
    FROM public.listings_price_history h
),
history_agg AS (
    SELECT
        listing_hash,
        COUNT(*)::INT AS snapshots_count,
        BOOL_OR(prev_price IS NOT NULL AND price < prev_price) AS had_price_drop,
        MAX(initial_price) AS initial_price
    FROM history_deltas
    GROUP BY listing_hash
)
SELECT
    lc.listing_hash,
    lc.portal,
    lc.external_id,
    lc.url,
    lc.title,
    lc.city,
    lc.neighborhood,
    lc.property_type,
    lc.operation_type,
    lc.currency,
    COALESCE(ha.initial_price, lc.price) AS initial_price,
    lc.price AS current_price,
    ROUND(
        CASE
            WHEN COALESCE(ha.initial_price, lc.price) > 0
            THEN ((lc.price - COALESCE(ha.initial_price, lc.price)) / COALESCE(ha.initial_price, lc.price)) * 100.0
            ELSE 0.0
        END,
        2
    ) AS price_variation_pct,
    lc.first_seen_at,
    lc.last_seen_at,
    GREATEST(0, (lc.last_seen_at::DATE - lc.first_seen_at::DATE))::INT AS days_on_market,
    COALESCE(ha.snapshots_count, 1) AS price_snapshots_count,
    COALESCE(ha.had_price_drop, FALSE) AS had_price_drop,
    lc.is_active
FROM public.listings_current lc
LEFT JOIN history_agg ha
    ON ha.listing_hash = lc.listing_hash;


-- -----------------------------------------------------------------------------
-- 3. v_portal_quality
-- Tasa de rechazo en ingesta y % de completitud de atributos críticos
-- (area_m2, neighborhood, bedrooms) agrupado por portal.
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW public.v_portal_quality
WITH (security_invoker = true) AS
WITH run_stats AS (
    SELECT
        portal,
        COUNT(*)::INT AS total_runs,
        COALESCE(SUM(fetched_count), 0)::BIGINT AS total_fetched,
        COALESCE(SUM(rejected_count), 0)::BIGINT AS total_rejected,
        COUNT(*) FILTER (WHERE status = 'FAILED')::INT AS failed_runs
    FROM public.pipeline_runs
    GROUP BY portal
),
listing_completeness AS (
    SELECT
        portal,
        COUNT(*)::INT AS active_listings_count,
        ROUND(
            100.0 * COUNT(*) FILTER (WHERE area_m2 IS NOT NULL AND area_m2 > 0) / NULLIF(COUNT(*), 0),
            2
        ) AS area_m2_completeness_pct,
        ROUND(
            100.0 * COUNT(*) FILTER (WHERE neighborhood IS NOT NULL AND BTRIM(neighborhood) <> '') / NULLIF(COUNT(*), 0),
            2
        ) AS neighborhood_completeness_pct,
        ROUND(
            100.0 * COUNT(*) FILTER (WHERE bedrooms IS NOT NULL) / NULLIF(COUNT(*), 0),
            2
        ) AS bedrooms_completeness_pct
    FROM public.listings_current
    GROUP BY portal
)
SELECT
    COALESCE(lc.portal, rs.portal) AS portal,
    COALESCE(rs.total_runs, 0) AS total_runs,
    COALESCE(rs.failed_runs, 0) AS failed_runs,
    COALESCE(rs.total_fetched, 0) AS total_fetched,
    COALESCE(rs.total_rejected, 0) AS total_rejected,
    COALESCE(
        ROUND(100.0 * rs.total_rejected / NULLIF(rs.total_fetched, 0), 2),
        0.00
    ) AS rejection_rate_pct,
    COALESCE(lc.active_listings_count, 0) AS valid_listings_stored,
    COALESCE(lc.area_m2_completeness_pct, 0.00) AS area_m2_completeness_pct,
    COALESCE(lc.neighborhood_completeness_pct, 0.00) AS neighborhood_completeness_pct,
    COALESCE(lc.bedrooms_completeness_pct, 0.00) AS bedrooms_completeness_pct
FROM listing_completeness lc
FULL OUTER JOIN run_stats rs
    ON rs.portal = lc.portal;
