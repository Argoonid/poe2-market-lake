CREATE OR REPLACE VIEW v_exchange_enriched AS
WITH fx_raw AS (
    SELECT DISTINCT ON (t.league_id, t.captured_at)
        t.league_id,
        t.captured_at AS valid_from,
        CASE
            WHEN t.primary_currency = 'divine' AND t.primary_value > 0
                THEN (1.0::numeric / t.primary_value)
            WHEN t.primary_currency = 'exalted' AND t.divine_value > 0
                THEN (1.0::numeric / t.divine_value)
            ELSE NULL
        END AS exalted_per_divine
    FROM exchange_ticks t
    JOIN catalog_items c ON c.item_uid = t.item_uid
    WHERE c.item_group = 'exchange'
      AND (c.external_id = 'exalted' OR lower(c.name) = 'exalted orb')
    ORDER BY t.league_id, t.captured_at, t.id DESC
),
fx_numbered AS (
    SELECT
        league_id,
        valid_from,
        exalted_per_divine,
        ROW_NUMBER() OVER (PARTITION BY league_id ORDER BY valid_from) AS rn,
        LEAD(valid_from) OVER (PARTITION BY league_id ORDER BY valid_from) AS next_valid_from
    FROM fx_raw
    WHERE exalted_per_divine IS NOT NULL
),
fx_timeline AS (
    SELECT
        league_id,
        CASE WHEN rn = 1 THEN '-infinity'::timestamptz ELSE valid_from END AS valid_from,
        COALESCE(next_valid_from, 'infinity'::timestamptz) AS valid_to,
        exalted_per_divine
    FROM fx_numbered
)
SELECT
    t.id,
    t.run_id,
    t.league_id,
    l.slug AS league_slug,
    t.item_uid,
    c.external_id,
    c.name,
    c.category,
    t.captured_at,
    date_trunc('day', t.captured_at AT TIME ZONE 'UTC')::date AS day_utc,
    EXTRACT(HOUR FROM t.captured_at AT TIME ZONE 'UTC')::int AS hour_utc,
    EXTRACT(ISODOW FROM t.captured_at AT TIME ZONE 'UTC')::int AS dow_utc,
    t.primary_currency,
    fx.exalted_per_divine,
    CASE
        WHEN t.primary_currency = 'divine' THEN t.primary_value
        ELSE COALESCE(t.divine_value, t.primary_value / NULLIF(fx.exalted_per_divine, 0))
    END AS price_divine,
    CASE
        WHEN t.primary_currency = 'exalted' THEN t.primary_value
        ELSE t.primary_value * fx.exalted_per_divine
    END AS price_exalted,
    CASE
        WHEN t.primary_currency = 'divine' THEN t.volume_primary_value
        ELSE t.volume_primary_value / NULLIF(fx.exalted_per_divine, 0)
    END AS volume_divine,
    CASE
        WHEN t.primary_currency = 'exalted' THEN t.volume_primary_value
        ELSE t.volume_primary_value * fx.exalted_per_divine
    END AS volume_exalted,
    t.max_volume_currency,
    t.max_volume_rate,
    t.est_gold_fee
FROM exchange_ticks t
JOIN catalog_items c ON c.item_uid = t.item_uid
JOIN leagues l ON l.league_id = t.league_id
LEFT JOIN fx_timeline fx
    ON fx.league_id = t.league_id
   AND t.captured_at >= fx.valid_from
   AND t.captured_at < fx.valid_to;


CREATE OR REPLACE VIEW v_market_signals_24h AS
WITH league_latest_ts AS (
    SELECT
        league_id,
        MAX(captured_at) AS max_ts
    FROM exchange_ticks
    GROUP BY league_id
),
window_24h AS (
    SELECT e.*
    FROM v_exchange_enriched e
    JOIN league_latest_ts m ON m.league_id = e.league_id
    WHERE e.captured_at >= m.max_ts - INTERVAL '24 hours'
),
stats_24h AS (
    SELECT
        league_id,
        item_uid,
        COUNT(*) AS samples_24h,
        AVG(price_exalted) AS avg_24h_ex,
        STDDEV_POP(price_exalted) AS std_24h_ex,
        MIN(price_exalted) AS min_24h_ex,
        MAX(price_exalted) AS max_24h_ex,
        AVG(volume_divine) AS avg_vol_24h_div
    FROM window_24h
    GROUP BY league_id, item_uid
),
latest AS (
    SELECT DISTINCT ON (league_id, item_uid)
        league_id,
        league_slug,
        item_uid,
        external_id,
        name,
        category,
        captured_at AS last_captured_at,
        price_divine AS latest_price_div,
        price_exalted AS latest_price_ex,
        volume_divine AS latest_vol_div,
        volume_exalted AS latest_vol_ex
    FROM window_24h
    ORDER BY league_id, item_uid, captured_at DESC
),
scored AS (
    SELECT
        l.*,
        s.samples_24h,
        s.avg_24h_ex,
        s.min_24h_ex,
        s.max_24h_ex,
        s.avg_vol_24h_div,
        ((l.latest_price_ex - s.avg_24h_ex) / NULLIF(s.avg_24h_ex, 0)) * 100.0 AS pct_vs_avg_24h,
        (l.latest_price_ex - s.avg_24h_ex) / NULLIF(s.std_24h_ex, 0) AS z_score_24h,
        l.latest_vol_div / NULLIF(s.avg_vol_24h_div, 0) AS vol_ratio_24h
    FROM latest l
    JOIN stats_24h s
        ON s.league_id = l.league_id
       AND s.item_uid = l.item_uid
)
SELECT
    league_id,
    league_slug,
    item_uid,
    external_id,
    name,
    category,
    last_captured_at,
    samples_24h,
    ROUND(latest_price_div, 4) AS latest_price_div,
    ROUND(latest_price_ex, 2) AS latest_price_ex,
    ROUND(avg_24h_ex, 2) AS avg_24h_ex,
    ROUND(min_24h_ex, 2) AS min_24h_ex,
    ROUND(max_24h_ex, 2) AS max_24h_ex,
    ROUND(pct_vs_avg_24h, 2) AS pct_vs_avg_24h,
    ROUND(z_score_24h, 2) AS z_score_24h,
    ROUND(latest_vol_div, 2) AS latest_vol_div,
    ROUND(latest_vol_ex, 1) AS latest_vol_ex,
    ROUND(avg_vol_24h_div, 2) AS avg_vol_24h_div,
    ROUND(vol_ratio_24h, 2) AS vol_ratio_24h,
    CASE
        WHEN samples_24h < 3 THEN 'WARMING_UP'
        WHEN COALESCE(latest_vol_div, 0) < 1.0 THEN 'LOW_LIQUIDITY'
        WHEN z_score_24h <= -1.25 AND pct_vs_avg_24h <= -8.0 AND latest_vol_div >= 5.0 THEN 'BUY_DIP'
        WHEN pct_vs_avg_24h >= 15.0 AND COALESCE(vol_ratio_24h, 0) <= 0.65 THEN 'FAKE_PUMP'
        WHEN pct_vs_avg_24h >= 12.0 AND COALESCE(vol_ratio_24h, 0) >= 1.40 AND latest_vol_div >= 5.0 THEN 'BREAKOUT_WITH_VOL'
        ELSE 'NEUTRAL'
    END AS signal_tag
FROM scored;


CREATE OR REPLACE VIEW v_intraday_seasonality AS
WITH daily_norm AS (
    SELECT
        league_id,
        league_slug,
        item_uid,
        name,
        category,
        day_utc,
        hour_utc,
        price_exalted,
        volume_divine,
        AVG(price_exalted) OVER (PARTITION BY league_id, item_uid, day_utc) AS day_avg_ex
    FROM v_exchange_enriched
    WHERE price_exalted IS NOT NULL
)
SELECT
    league_id,
    league_slug,
    item_uid,
    name,
    category,
    hour_utc,
    COUNT(*) AS observations,
    COUNT(DISTINCT day_utc) AS days_observed,
    ROUND(AVG(((price_exalted - day_avg_ex) / NULLIF(day_avg_ex, 0)) * 100.0), 2) AS avg_rel_dev_pct,
    ROUND(AVG(price_exalted), 2) AS avg_price_ex,
    ROUND(AVG(volume_divine), 2) AS avg_vol_div
FROM daily_norm
GROUP BY league_id, league_slug, item_uid, name, category, hour_utc;


CREATE OR REPLACE VIEW v_patch_event_impact AS
SELECT
    pe.event_id,
    pe.event_key,
    pe.patch_version,
    pe.title AS event_title,
    pe.occurred_at,
    e.league_slug,
    e.item_uid,
    e.name,
    e.category,
    COUNT(*) FILTER (WHERE e.captured_at < pe.occurred_at) AS pre_samples,
    COUNT(*) FILTER (WHERE e.captured_at >= pe.occurred_at) AS post_samples,
    ROUND(AVG(e.price_exalted) FILTER (WHERE e.captured_at < pe.occurred_at), 2) AS pre_avg_ex,
    ROUND(AVG(e.price_exalted) FILTER (WHERE e.captured_at >= pe.occurred_at), 2) AS post_avg_ex,
    ROUND(
        (
            (AVG(e.price_exalted) FILTER (WHERE e.captured_at >= pe.occurred_at)
             - AVG(e.price_exalted) FILTER (WHERE e.captured_at < pe.occurred_at))
            / NULLIF(AVG(e.price_exalted) FILTER (WHERE e.captured_at < pe.occurred_at), 0)
        ) * 100.0,
        2
    ) AS price_change_pct,
    ROUND(AVG(e.volume_divine) FILTER (WHERE e.captured_at < pe.occurred_at), 2) AS pre_avg_vol_div,
    ROUND(AVG(e.volume_divine) FILTER (WHERE e.captured_at >= pe.occurred_at), 2) AS post_avg_vol_div
FROM patch_events pe
JOIN v_exchange_enriched e
    ON e.league_id = pe.league_id
   AND e.captured_at >= pe.occurred_at - INTERVAL '12 hours'
   AND e.captured_at <= pe.occurred_at + INTERVAL '24 hours'
GROUP BY
    pe.event_id,
    pe.event_key,
    pe.patch_version,
    pe.title,
    pe.occurred_at,
    e.league_slug,
    e.item_uid,
    e.name,
    e.category;