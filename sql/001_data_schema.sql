-- =============================================================================
-- ARCHIVO: sql/001_data_schema.sql
-- PROYECTO: metabuscador-inmobiliario-py (Data & ML Engineering Layer)
-- MOTOR: PostgreSQL 15+ / Supabase
-- NOTA: Migración aditiva e idempotente. Preserva las 10 tablas transaccionales
--       originales en 3FN para no afectar los entrypoints web en Render.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- A) pipeline_runs (Observabilidad y trazabilidad de ejecuciones por portal)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.pipeline_runs (
    id BIGSERIAL PRIMARY KEY,
    portal TEXT NOT NULL,
    started_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    fetched_count INT NOT NULL DEFAULT 0 CHECK (fetched_count >= 0),
    inserted_count INT NOT NULL DEFAULT 0 CHECK (inserted_count >= 0),
    updated_count INT NOT NULL DEFAULT 0 CHECK (updated_count >= 0),
    rejected_count INT NOT NULL DEFAULT 0 CHECK (rejected_count >= 0),
    status TEXT NOT NULL DEFAULT 'RUNNING'
        CHECK (status IN ('RUNNING', 'SUCCESS', 'PARTIAL', 'FAILED')),
    error_summary TEXT
);

-- -----------------------------------------------------------------------------
-- B) raw_rejected (Tabla de cuarentena / Data Quality para payloads inválidos)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.raw_rejected (
    id BIGSERIAL PRIMARY KEY,
    run_id BIGINT REFERENCES public.pipeline_runs(id) ON DELETE SET NULL,
    portal TEXT NOT NULL,
    raw_payload JSONB NOT NULL,
    rejection_reason TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- -----------------------------------------------------------------------------
-- C) listings_current (Estado actual deduplicado por listing_hash estable)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.listings_current (
    listing_hash TEXT PRIMARY KEY,
    portal TEXT NOT NULL,
    external_id TEXT,
    url TEXT NOT NULL,
    title TEXT,
    property_type TEXT,
    operation_type TEXT CHECK (operation_type IS NULL OR operation_type IN ('alquiler', 'venta')),
    city TEXT,
    neighborhood TEXT,
    currency TEXT NOT NULL CHECK (currency IN ('PYG', 'USD')),
    price NUMERIC(15, 2) NOT NULL CHECK (price > 0),
    area_m2 NUMERIC(10, 2) CHECK (area_m2 IS NULL OR area_m2 > 0),
    bedrooms INT CHECK (bedrooms IS NULL OR bedrooms >= 0),
    bathrooms INT CHECK (bathrooms IS NULL OR bathrooms >= 0),
    first_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    is_active BOOLEAN NOT NULL DEFAULT TRUE
);

-- -----------------------------------------------------------------------------
-- D) listings_price_history (Serie temporal diaria de precios y estado activo)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS public.listings_price_history (
    id BIGSERIAL PRIMARY KEY,
    listing_hash TEXT NOT NULL REFERENCES public.listings_current(listing_hash) ON DELETE CASCADE,
    captured_at DATE NOT NULL,
    currency TEXT NOT NULL CHECK (currency IN ('PYG', 'USD')),
    price NUMERIC(15, 2) NOT NULL CHECK (price > 0),
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT uq_listings_price_history_hash_date UNIQUE (listing_hash, captured_at)
);

-- -----------------------------------------------------------------------------
-- ÍNDICES DE RENDIMIENTO E INTEGRIDAD REFERENCIAL
-- -----------------------------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_portal_started
    ON public.pipeline_runs (portal, started_at DESC);

CREATE INDEX IF NOT EXISTS idx_raw_rejected_run_id
    ON public.raw_rejected (run_id);

CREATE INDEX IF NOT EXISTS idx_raw_rejected_portal_created
    ON public.raw_rejected (portal, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_listings_current_portal_active
    ON public.listings_current (portal, is_active);

CREATE INDEX IF NOT EXISTS idx_listings_current_zone_type
    ON public.listings_current (city, neighborhood, property_type, operation_type)
    WHERE is_active = TRUE;

CREATE INDEX IF NOT EXISTS idx_listings_current_first_seen
    ON public.listings_current (first_seen_at, last_seen_at);

CREATE INDEX IF NOT EXISTS idx_listings_price_history_hash_date
    ON public.listings_price_history (listing_hash, captured_at DESC);

-- -----------------------------------------------------------------------------
-- SEGURIDAD EN SUPABASE: ROW LEVEL SECURITY (RLS)
-- El pipeline backend/CI escribe con credenciales de servidor (postgres /
-- service_role). Se habilita RLS en public para proteger la Data API y se
-- permite lectura controlada para consultas analíticas con security_invoker.
-- -----------------------------------------------------------------------------
ALTER TABLE public.pipeline_runs ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.raw_rejected ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.listings_current ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.listings_price_history ENABLE ROW LEVEL SECURITY;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'listings_current' AND policyname = 'listings_current_read_policy'
    ) THEN
        CREATE POLICY listings_current_read_policy
            ON public.listings_current
            FOR SELECT
            TO anon, authenticated
            USING (true);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'listings_price_history' AND policyname = 'listings_price_history_read_policy'
    ) THEN
        CREATE POLICY listings_price_history_read_policy
            ON public.listings_price_history
            FOR SELECT
            TO anon, authenticated
            USING (true);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'pipeline_runs' AND policyname = 'pipeline_runs_read_policy'
    ) THEN
        CREATE POLICY pipeline_runs_read_policy
            ON public.pipeline_runs
            FOR SELECT
            TO authenticated
            USING (true);
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM pg_policies
        WHERE schemaname = 'public' AND tablename = 'raw_rejected' AND policyname = 'raw_rejected_read_policy'
    ) THEN
        CREATE POLICY raw_rejected_read_policy
            ON public.raw_rejected
            FOR SELECT
            TO authenticated
            USING (true);
    END IF;
END
$$;
