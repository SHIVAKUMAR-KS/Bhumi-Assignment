"""Boundary correction pipeline: global shift + per-plot boundary alignment."""

from __future__ import annotations

import statistics
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import rasterio
from rasterio.features import rasterize
from scipy.ndimage import zoom
from shapely.affinity import translate

from bhume.baseline import _utm_for
from bhume.geo import geom_to_imagery_crs, open_imagery


@dataclass
class PlotResult:
    plot_number: str
    status: str
    confidence: float | None
    method_note: str
    geometry: object
    edge_score: float


def _recorded_total_sqm(row) -> float | None:
    recorded = row.get('recorded_area_sqm')
    if recorded is None or recorded <= 0:
        return None
    pot = (row.get('pot_kharaba_ha') or 0) * 10_000
    return float(recorded + pot)


def area_ratio(row) -> float | None:
    total = _recorded_total_sqm(row)
    if total is None or total <= 0:
        return None
    return float(row['map_area_sqm']) / total


def estimate_global_shift(village) -> tuple[float, float, str]:
    """Median centroid shift in local UTM (metres)."""
    if village.example_truths is None:
        return 0.0, 0.0, 'no example truths; zero shift'

    utm = _utm_for(village.example_truths.geometry.iloc[0])
    official_u = village.plots.to_crs(utm)
    truth_u = village.example_truths.to_crs(utm)

    dxs, dys = [], []
    for pn in village.example_truths.index:
        if pn not in official_u.index:
            continue
        o = official_u.loc[pn, 'geometry'].centroid
        t = truth_u.loc[pn, 'geometry'].centroid
        dxs.append(t.x - o.x)
        dys.append(t.y - o.y)
    if not dxs:
        return 0.0, 0.0, 'no overlapping truths; zero shift'

    mdx, mdy = statistics.median(dxs), statistics.median(dys)
    return mdx, mdy, f'global median shift dx={mdx:.1f}m dy={mdy:.1f}m'


def _edge_alignment_score(src_img, src_bnd, geom_4326, dx: float, dy: float) -> float:
    """Mean boundary-raster value along the shifted polygon outline (imagery CRS metres)."""
    g = translate(geom_to_imagery_crs(src_img, geom_4326), dx, dy)
    minx, miny, maxx, maxy = g.bounds
    pad = 5.0
    left, bottom, right, top = minx - pad, miny - pad, maxx + pad, maxy + pad
    dl, db, dr, dt = src_img.bounds
    left, bottom = max(left, dl), max(bottom, db)
    right, top = min(right, dr), min(top, dt)
    if right <= left or top <= bottom:
        return -1.0

    window = rasterio.windows.from_bounds(left, bottom, right, top, transform=src_img.transform)
    tf = src_img.window_transform(window)
    h, w = int(window.height), int(window.width)
    if h < 5 or w < 5:
        return -1.0

    edge = rasterize([(g.boundary, 1)], out_shape=(h, w), transform=tf, fill=0, dtype=np.uint8)
    edge_sum = int(edge.sum())
    if edge_sum == 0:
        return -1.0

    scale = src_img.width / src_bnd.width
    bwin = rasterio.windows.Window(
        window.col_off / scale,
        window.row_off / scale,
        window.width / scale,
        window.height / scale,
    )
    bnd = src_bnd.read(1, window=bwin).astype(np.float32)
    if bnd.shape != edge.shape:
        bnd = zoom(bnd, (h / bnd.shape[0], w / bnd.shape[1]), order=0)

    return float((edge * bnd).sum()) / edge_sum


def _search_local_shift(
    src_img,
    src_bnd,
    geom_4326,
    base_dx: float,
    base_dy: float,
    *,
    max_deviation_m: float = 12.0,
) -> tuple[float, float, float]:
    """Refine shift near the global offset."""
    best = (base_dx, base_dy, _edge_alignment_score(src_img, src_bnd, geom_4326, base_dx, base_dy))
    for step, radius in ((3.0, max_deviation_m), (1.0, 4.0)):
        bx, by, _ = best
        lo_x, hi_x = base_dx - max_deviation_m, base_dx + max_deviation_m
        lo_y, hi_y = base_dy - max_deviation_m, base_dy + max_deviation_m
        xs = np.arange(max(bx - radius, lo_x), min(bx + radius, hi_x) + step * 0.5, step)
        ys = np.arange(max(by - radius, lo_y), min(by + radius, hi_y) + step * 0.5, step)
        for dx in xs:
            for dy in ys:
                score = _edge_alignment_score(src_img, src_bnd, geom_4326, dx, dy)
                if score > best[2]:
                    best = (float(dx), float(dy), score)
    return best


def _shifted_geometry_4326(geom_4326, dx: float, dy: float, utm: str):
    """Apply a UTM-metre shift to a lon/lat polygon."""
    shifted_u = translate(gpd.GeoDataFrame({'geometry': [geom_4326]}, crs='EPSG:4326').to_crs(utm).geometry.iloc[0], dx, dy)
    return gpd.GeoDataFrame({'geometry': [shifted_u]}, crs=utm).to_crs('EPSG:4326').geometry.iloc[0]


def _confidence(edge_score: float, ratio: float | None, local_gain: float, deviation_m: float) -> float:
    edge_conf = np.clip((edge_score - 45.0) / 90.0, 0.0, 1.0)
    if ratio is None:
        area_conf = 0.40
    else:
        area_conf = float(np.clip(1.0 - abs(ratio - 1.0) / 0.30, 0.0, 1.0))
    gain_conf = float(np.clip(local_gain / 30.0, 0.0, 1.0))
    dev_conf = float(np.clip(1.0 - deviation_m / 15.0, 0.0, 1.0))
    return round(float(0.45 * edge_conf + 0.30 * area_conf + 0.15 * gain_conf + 0.10 * dev_conf), 3)


def predict_plot(
    village,
    plot_number: str,
    src_img,
    src_bnd,
    utm: str,
    global_dx: float,
    global_dy: float,
    *,
    min_edge_score: float = 55.0,
    min_confidence: float = 0.45,
    max_area_ratio: float = 1.35,
    min_area_ratio: float = 0.70,
    min_local_gain: float = 8.0,
) -> PlotResult:
    row = village.plots.loc[str(plot_number)]
    geom = row.geometry
    ratio = area_ratio(row)

    base_score = _edge_alignment_score(src_img, src_bnd, geom, global_dx, global_dy)
    dx, dy, edge_score = _search_local_shift(src_img, src_bnd, geom, global_dx, global_dy)
    deviation = float(np.hypot(dx - global_dx, dy - global_dy))
    local_gain = edge_score - base_score

    # Keep the global shift unless local alignment is clearly better.
    if local_gain < min_local_gain:
        dx, dy, edge_score = global_dx, global_dy, base_score
        deviation = 0.0
        local_gain = 0.0

    conf = _confidence(edge_score, ratio, local_gain, deviation)

    area_bad = ratio is not None and (ratio < min_area_ratio or ratio > max_area_ratio)
    weak_edge = edge_score < min_edge_score
    low_conf = conf < min_confidence

    if area_bad or weak_edge or low_conf:
        reason = (
            f'flagged: area_ratio={ratio:.2f}' if area_bad else
            f'flagged: weak boundary signal (score={edge_score:.0f})' if weak_edge else
            f'flagged: low confidence ({conf:.2f})'
        )
        if ratio is None and area_bad:
            reason = 'flagged: no recorded area'
        return PlotResult(
            plot_number=str(plot_number),
            status='flagged',
            confidence=None,
            method_note=reason,
            geometry=geom,
            edge_score=edge_score,
        )

    shifted_4326 = _shifted_geometry_4326(geom, dx, dy, utm)
    note = f'boundary-aligned shift dx={dx:.1f}m dy={dy:.1f}m score={edge_score:.0f}'
    if ratio is not None:
        note += f' area_ratio={ratio:.2f}'
    if local_gain < min_local_gain:
        note = f'global shift dx={dx:.1f}m dy={dy:.1f}m score={edge_score:.0f}'

    return PlotResult(
        plot_number=str(plot_number),
        status='corrected',
        confidence=conf,
        method_note=note,
        geometry=shifted_4326,
        edge_score=edge_score,
    )


def predict_village(
    village,
    *,
    progress_every: int = 200,
    plot_limit: int | None = None,
) -> gpd.GeoDataFrame:
    """Run the full village pipeline and return a contract-shaped GeoDataFrame."""
    global_dx, global_dy, shift_note = estimate_global_shift(village)
    utm = _utm_for(village.plots.geometry.iloc[0])

    if village.boundaries_path is None:
        raise ValueError(f'{village.slug} has no boundaries.tif — boundary alignment requires it')

    plot_ids = list(village.plots.index)
    if plot_limit is not None:
        plot_ids = plot_ids[:plot_limit]

    rows = []
    with open_imagery(village.imagery_path) as src_img, rasterio.open(village.boundaries_path) as src_bnd:
        for i, pn in enumerate(plot_ids, start=1):
            result = predict_plot(village, pn, src_img, src_bnd, utm, global_dx, global_dy)
            rows.append(result)
            if progress_every and i % progress_every == 0:
                print(f'  processed {i}/{len(plot_ids)} plots…', flush=True)

    gdf = gpd.GeoDataFrame(
        [
            {
                'plot_number': r.plot_number,
                'status': r.status,
                'confidence': r.confidence,
                'method_note': r.method_note,
                'geometry': r.geometry,
            }
            for r in rows
        ],
        crs='EPSG:4326',
    )
    n_corr = int((gdf['status'] == 'corrected').sum())
    n_flag = int((gdf['status'] == 'flagged').sum())
    print(f'  {shift_note}')
    print(f'  {n_corr} corrected · {n_flag} flagged')
    return gdf
