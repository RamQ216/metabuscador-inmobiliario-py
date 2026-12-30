# Arquitectura de Data & ML Engineering — `metabuscador-inmobiliario-py`

Evolución del motor de extracción inmobiliaria de Paraguay (**RE/MAX Paraguay** e **InfoCasas Paraguay**) hacia un pipeline reproducible, observable, analítico y listo para Machine Learning tabular, manteniendo una arquitectura ligera de **costo \$0 USD** sin romper los entrypoints web desplegados en Render.

---

## 1. Principios de Diseño (Sin Sobreingeniería)

| Decisión | Implementación Elegida | Alternativa Descartada y Trade-off |
| :--- | :--- | :--- |
| **Orquestación** | GitHub Actions (`cron: '0 3 * * *'` + `workflow_dispatch`) | *Airflow / Prefect*: innecesarios para un batch diario de <10k filas; Actions provee logs, secretos y alertas gratis. |
| **Almacenamiento & Analítica** | PostgreSQL 17 en Supabase (`sql/001` y `sql/002`) | *Spark / DuckDB externo*: Postgres resuelve `PERCENTILE_CONT`, window functions (`LAG`) y upserts atómicos en milisegundos. |
| **Calidad de Datos** | Contratos `Pydantic v2` + Tabla de cuarentena `raw_rejected` | *Abortar corrida ante un error*: un anuncio mal cargado en origen no debe frenar el resto del lote válido. |
| **Compatibilidad Web** | Sincronización dual (`listings_current` + modelo 3FN existente) | *Reescribir API Flask*: preserva intactos `backend/wsgi.py` y `/api/v1/maintenance/run-scraper` en Render. |
| **ML Tabular** | `ZoneMedianBaseline` vs `LightGBM` (`regression_l1` en log-escala) | *Split aleatorio / LLMs*: el split temporal evita *data leakage*; optimizar `log(USD/m²)` equilibra alquileres y ventas. |

---

## 2. Diagrama de Arquitectura End-to-End

```mermaid
flowchart LR
    subgraph Portales["Fuentes Web (Paraguay)"]
        R["RE/MAX Paraguay"]
        I["InfoCasas Paraguay"]
    end

    subgraph Ingesta["data_pipeline/ (Python + Pydantic v2)"]
        S["Scrapers HTML<br/>parse_remax / parse_infocasas"]
        N["normalizer.py<br/>Moneda PYG/USD, m², Zonas"]
        D["deduplicator.py<br/>SHA-256 listing_hash"]
        C{"contracts.py<br/>ListingContract"}
        O["observability.py<br/>Anti-Silent-Failures"]
    end

    subgraph Supabase["Supabase PostgreSQL 17 (RLS + Security Invoker)"]
        LC[("listings_current<br/>Upsert Idempotente")]
        LH[("listings_price_history<br/>Serie Diaria UNIQUE")]
        RR[("raw_rejected<br/>Cuarentena JSONB")]
        PR[("pipeline_runs<br/>Auditoría de Corridas")]
        V["Vistas SQL Analíticas<br/>v_price_per_m2_by_zone<br/>v_days_on_market<br/>v_portal_quality"]
    end

    subgraph ML["ml/ (Validación Temporal)"]
        F["features.py<br/>Sin Fuga de Target"]
        B["ZoneMedianBaseline<br/>vs TabularLGBMModel"]
        E["evaluate.py<br/>MAE / MAPE + Anomalías"]
    end

    R --> S
    I --> S
    S --> N --> D --> C
    C -- "Válido" --> LC
    LC --> LH
    C -- "Inválido (Precio 0 / Moneda errónea)" --> RR
    S --> O --> PR
    LC --> V
    LH --> V
    PR --> V
    LC --> F --> B --> E
```

---

## 3. Esquema de Datos y Reglas de Calidad

### 3.1 Tablas del Pipeline (`sql/001_data_schema.sql`)
- **`pipeline_runs`**: Registra `started_at`, `finished_at`, `fetched_count`, `inserted_count`, `updated_count`, `rejected_count`, `status` (`RUNNING`, `SUCCESS`, `PARTIAL`, `FAILED`) y `error_summary`.
- **`raw_rejected`**: Almacena el `raw_payload` (`JSONB`) y el `rejection_reason` exacto devuelto por Pydantic vinculado a `run_id`.
- **`listings_current`**: Estado vigente deduplicado por `listing_hash = SHA256(portal + external_id | canonical_url)`. Preserva `first_seen_at = LEAST(...)` y actualiza `last_seen_at = GREATEST(...)`.
- **`listings_price_history`**: Serie histórica diaria con restricción `UNIQUE(listing_hash, captured_at)` para medir rebajas y *Days on Market* (DOM) sin duplicar re-ejecuciones del mismo día.

### 3.2 Contratos Pydantic y Caso Real Detectado en Cuarentena
`data_pipeline/contracts.py` impone rangos plausibles diferenciados por `(currency, operation_type)` para impedir mezclar Guaraníes con Dólares:
- `PYG`: Alquiler `[300.000, 250.000.000]` Gs. | Venta `[15.000.000, 150.000.000.000]` Gs.
- `USD`: Alquiler `[50, 50.000]` USD | Venta `[2.000, 25.000.000]` USD.
- `area_m2`: opcional, pero si existe debe cumplir `0 < area_m2 < 100.000`.

> **Hallazgo real en producción (`raw_rejected`, `IC-194704231`):** Durante la corrida en vivo contra InfoCasas Paraguay, se detectó automáticamente una vivienda en Capiatá cargada en el portal con precio **`U$S 280.000.000`** (error humano del agente al cargar Guaraníes con símbolo de Dólares). El contrato bloqueó su ingreso a `listings_current` y registró el payload en `raw_rejected` sin abortar los otros 47 anuncios válidos del portal.

### 3.3 Reglas Anti-Fallos Silenciosos (`observability.py` + `scrape.yml`)
1. **`fetched_count == 0`** $\rightarrow$ `status = 'FAILED'` y `exit code 1` en GitHub Actions.
2. **`inserted_count + updated_count == 0`** (100% de anuncios rechazados por cambio de selectores de precio/moneda) $\rightarrow$ `status = 'FAILED'` y `exit code 1`.
3. **`fetched_count < 0.5 * promedio_ultimos_7_dias`** $\rightarrow$ `status = 'PARTIAL'` y anotación `::warning` en GitHub Actions alertando degradación parcial de HTML.

---

## 4. Resultados Medidos en Vistas Analíticas (Supabase `inmuebles-py`)

Tipo de cambio referencial documentado en vistas y ML: **`1 USD = 7.800 PYG`** (referencia BCP).

### 4.1 Calidad y Completitud por Portal (`v_portal_quality`)

| Portal | Corridas | Extraídos | Rechazados | % Rechazo | Válidos Activos | % `area_m2` | % `neighborhood` | % `bedrooms` |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `infocasas` | 4 | 49 | 2 | **4.08%** | 47 | **100.00%** | **100.00%** | **97.87%** |
| `remax` | 3 | 9 | 1 | **11.11%** | 6 | **100.00%** | **100.00%** | **100.00%** |

### 4.2 Muestra de Precio/m² por Zona (`v_price_per_m2_by_zone`)

| Ciudad | Barrio | Tipo | Operación | Moneda | Muestras | Mediana Nativa / m² | Mediana Ref. USD / m² |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | :---: |
| Asunción | Villa Morra | Departamento | venta | USD | 3 | 1,519.45 USD | **1,519.45 USD/m²** |
| Asunción | Santísima Trinidad | Departamento | venta | USD | 2 | 1,447.39 USD | **1,447.39 USD/m²** |
| Asunción | Herrera | Departamento | alquiler | USD | 3 | 12.59 USD | **12.59 USD/m²** |
| Asunción | Ycuá Satí | Departamento | alquiler | PYG | 2 | 90,833.33 PYG | **11.65 USD/m²** |
| Asunción | Mburucuyá | Casa | alquiler | USD | 3 | 10.08 USD | **10.08 USD/m²** |
| Asunción | Sajonia | Departamento | alquiler | PYG | 2 | 49,523.81 PYG | **6.35 USD/m²** |

### 4.3 Seguimiento Temporal y Rebajas (`v_days_on_market`)
- Ejemplo verificado `RMX-301` (*Villa Morra, Asunción*): `initial_price = 700.00 USD` $\rightarrow$ `current_price = 650.00 USD` (`price_variation_pct = -7.14%`, `days_on_market = 4`, `had_price_drop = true`).

---

## 5. Evaluación de Machine Learning Tabular (Sin Data Leakage)

### 5.1 Protocolo de Validación Temporal
- **Prohibido `train_test_split` aleatorio**: `temporal_train_test_split` ordena por `(first_seen_at, listing_hash)`, deduplica por `listing_hash` y verifica por aserción `max(train.timestamp) <= min(test.timestamp)` y disyunción total de hashes (`zero_leakage_verified = true`).
- **Partición evaluada sobre datos reales en Supabase (`N = 53` anuncios válidos)**:
  - `train_size = 40` (`2026-12-25` al `2026-12-28`)
  - `test_size = 13` (último bloque temporal `25%`)
- **Modelos comparados**:
  1. **`ZoneMedianBaseline`**: Mediana jerárquica de `USD/m²` en `train` por `(operation_type, city, neighborhood, property_type)` con *backoff* automático a ciudad y operación para barrios nuevos.
  2. **`TabularLGBMModel`**: `LightGBM` (`objective="regression_l1"`) entrenado sobre `log(price_per_m2_usd)` usando variables categóricas nativas (`city`, `neighborhood`, `property_type`, `operation_type`, `portal`, `currency`) y morfología (`area_m2`, `log_area_m2`, `bedrooms`, `bathrooms`, `m2_per_bedroom`, `bath_per_bed_ratio`), ajustando vocabularios e imputación únicamente sobre `train`.

### 5.2 Métricas Reales Medidas (Bloque Temporal Holdout)

| Segmento Evaluado | Muestras Test | MAE Mediana Zona | MAE LightGBM | MAPE Mediana Zona | MAPE LightGBM | Mejora Relativa MAPE |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Global (Ref. USD/m²)** | 13 | 240.59 USD/m² | **218.19 USD/m²** | 36.72% | **36.59%** | **+0.35%** (-9.3% MAE) |
| **Moneda `USD` (USD/m²)** | 7 | 327.89 USD/m² | **292.66 USD/m²** | 33.12% | **25.25%** | **+23.76%** |
| **Moneda `PYG` (PYG/m²)** | 6 | 1,082,228 PYG/m² | **1,024,168 PYG/m²** | **40.91%** | 49.82% | -21.78% (-5.4% MAE) |
| **Operación `venta` (USD/m²)** | 8 | 389.60 USD/m² | **352.89 USD/m²** | 41.41% | **35.60%** | **+14.03%** |
| **Operación `alquiler` (USD/m²)** | 5 | **2.18 USD/m²** | 2.67 USD/m² | **29.21%** | 38.17% | -30.67% |

**Análisis de Trade-offs Medidos:**
- En **propiedades cotizadas en `USD` y operaciones de `venta`** (donde la superficie `area_m2` introduce economías de escala marcadas entre monoambientes de 32 m² y residencias de >350 m²), **LightGBM reduce el MAPE un 23.76% en USD y un 14.03% en ventas**, además de bajar el MAE global en ambas monedas.
- En **alquileres en `PYG` con tamaño muestral inicial pequeño (`N_train = 40`)**, la mediana jerárquica por barrio resulta más conservadora frente a casas de gran terreno (>500 m² en Los Laureles/Tembetary). A medida que las corridas nocturnas acumulen >500 anuncios activos, `min_child_samples` en LightGBM captura mejor esa cola sin sobreajustar.

---

## 6. Ejecución Reproducible

```bash
# 1. Instalar dependencias de desarrollo, testing y ML
pip install -r requirements-dev.txt

# 2. Ejecutar suite completa de tests (62 tests: normalizador, contratos, hash, scrapers HTML y ML temporal)
pytest -v

# 3. Ejecutar corrida del pipeline con observabilidad (usa DATABASE_URL o SQLite local)
python -m data_pipeline.runner --limit 25

# 4. Ejecutar evaluación temporal reproducible Baseline Mediana vs LightGBM
python -m ml.evaluate --test-fraction 0.25 --output-json ml_evaluation_report.json
```
