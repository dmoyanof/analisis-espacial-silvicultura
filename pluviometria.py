"""Red de pluviómetros de Bogotá: series diarias 2024‑2026, control de calidad e interpolación.

Fuente: reportes mensuales "Reportes_Acumulados_<mes>_<año>.xls" (una fila por día, una columna por
estación). La fuente advierte que son datos crudos no validados en su totalidad: aquí se aplica un
control de calidad explícito y documentado. Coordenadas de cada estación: ServletTipoSensores.json.
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).parent
CARPETA_DIARIA = DATA_DIR / "Precipitacion_diaria"
CATALOGO = DATA_DIR / "ServletTipoSensores.json"
CRS_GEO, CRS_METRICO = 4686, 3116

MAX_DIARIO_MM = 150      # por encima: físicamente inverosímil en Bogotá para un día → falla de sensor
MIN_COBERTURA = 0.75     # fracción mínima de días con dato para usar una estación en climatología
UMBRAL_DIA_FUERTE = 20   # mm/día
VENTANA_ANTECEDENTE = 60  # días: el ciclo de caídas sigue a la lluvia del mes + el mes anterior
IDW_K, IDW_P = 4, 2


def leer_series() -> pd.DataFrame:
    """Matriz diaria crudas: índice fecha, columnas estación (mm)."""
    partes = []
    for f in sorted(CARPETA_DIARIA.glob("*/*.xls")):
        d = pd.read_excel(f, header=1)
        d = d[d["FECHALECTURA"].astype(str).str.match(r"\d{4}-\d{2}-\d{2}")]  # quita "Número de Registros"
        d.index = pd.to_datetime(d.pop("FECHALECTURA").astype(str).str[:10])
        partes.append(d)
    w = pd.concat(partes).apply(pd.to_numeric, errors="coerce").sort_index()
    return w[~w.index.duplicated()]


def control_calidad(crudo: pd.DataFrame):
    """Devuelve (serie depurada, tabla de valores descartados, cobertura por estación)."""
    malo = (crudo < 0) | (crudo > MAX_DIARIO_MM)
    descartados = crudo[malo].stack().rename("mm").reset_index()
    descartados.columns = ["fecha", "estacion", "mm"]
    descartados["motivo"] = np.select(
        [descartados["mm"] < 0, descartados["mm"] > 100_000],
        ["Valor negativo", "Código de error del sensor (millones de mm)"],
        f"> {MAX_DIARIO_MM} mm en un día")
    limpio = crudo.mask(malo)
    cobertura = limpio.notna().mean().rename("cobertura")
    return limpio, descartados, cobertura


def catalogo_estaciones() -> pd.DataFrame:
    d = pd.DataFrame(json.loads(CATALOGO.read_text(encoding="utf-8"))["TipoSensores"])
    d = d.drop_duplicates("ESTACION").set_index("ESTACION")
    return d[["LATITUD", "LONGITUD", "LOCALIDAD", "ALTITUD"]]


def metricas_estaciones(serie: pd.DataFrame, cobertura: pd.Series) -> gpd.GeoDataFrame:
    """Climatología 2024‑2026 por estación + lluvia antecedente de los últimos 60 días."""
    cat = catalogo_estaciones()
    ids = [e for e in serie.columns if e in cat.index]
    s = serie[ids]
    validos = s.notna().sum()
    m = pd.DataFrame({
        "lluvia_anual_mm": s.sum() / validos * 365.25,          # media anual normalizada por días con dato
        "dias_fuertes_anio": (s >= UMBRAL_DIA_FUERTE).sum() / validos * 365.25,
        "max_diario_mm": s.max(),
        "cobertura": cobertura.reindex(ids),
    })
    # Lluvia antecedente: últimos N días disponibles y la misma ventana en años anteriores ("normal")
    fin = s.index.max()
    ini = fin - pd.Timedelta(days=VENTANA_ANTECEDENTE - 1)
    ventana = s.loc[ini:fin]
    m["lluvia_60d_mm"] = ventana.sum().where(ventana.notna().mean() >= 0.8)
    previas = []
    for k in (1, 2, 3):
        a, b = ini - pd.DateOffset(years=k), fin - pd.DateOffset(years=k)
        v = s.loc[a:b]
        previas.append(v.sum().where(v.notna().mean() >= 0.8))
    m["normal_60d_mm"] = pd.concat(previas, axis=1).mean(axis=1)
    m["estacion_util"] = m["cobertura"] >= MIN_COBERTURA
    g = gpd.GeoDataFrame(m, geometry=gpd.points_from_xy(cat.loc[ids, "LONGITUD"], cat.loc[ids, "LATITUD"]),
                         crs=CRS_GEO)
    g.index.name = "estacion"
    g.attrs.update(fecha_fin=fin, fecha_ini_60d=ini, sin_coordenadas=sorted(set(serie.columns) - set(ids)))
    return g


def idw(estaciones: gpd.GeoDataFrame, puntos: gpd.GeoSeries, columna: str) -> np.ndarray:
    """Interpolación por distancia inversa (k vecinos más cercanos con dato)."""
    e = estaciones[estaciones["estacion_util"] & estaciones[columna].notna()].to_crs(CRS_METRICO)
    p = puntos.to_crs(CRS_METRICO)
    X = np.c_[e.geometry.x, e.geometry.y]
    Y = np.c_[p.x, p.y]
    D = np.sqrt(((Y[:, None, :] - X[None, :, :]) ** 2).sum(-1))
    idx = np.argsort(D, axis=1)[:, :IDW_K]
    w = 1 / np.take_along_axis(D, idx, 1).clip(min=1) ** IDW_P
    return (w * e[columna].values[idx]).sum(1) / w.sum(1)


def superficie(estaciones: gpd.GeoDataFrame, zona: gpd.GeoDataFrame, celda_m=500) -> gpd.GeoDataFrame:
    """Malla de celdas cuadradas dentro del área urbana con la lluvia media anual interpolada."""
    urb = zona.to_crs(CRS_METRICO).union_all()
    x0, y0, x1, y1 = urb.bounds
    xs, ys = np.meshgrid(np.arange(x0, x1, celda_m), np.arange(y0, y1, celda_m))
    from shapely.geometry import box
    celdas = gpd.GeoDataFrame(geometry=[box(x, y, x + celda_m, y + celda_m)
                                        for x, y in zip(xs.ravel(), ys.ravel())], crs=CRS_METRICO)
    celdas = celdas[celdas.centroid.within(urb)].reset_index(drop=True)
    celdas["lluvia_anual_mm"] = idw(estaciones, celdas.centroid, "lluvia_anual_mm")
    celdas["dias_fuertes_anio"] = idw(estaciones, celdas.centroid, "dias_fuertes_anio")
    return celdas.to_crs(CRS_GEO)


def asignar_pluviometria(puntos: gpd.GeoDataFrame, estaciones: gpd.GeoDataFrame,
                         cortes: tuple[float, float], antecedente=False) -> gpd.GeoDataFrame:
    p = puntos.copy()
    p["lluvia_anual_mm"] = idw(estaciones, p.geometry, "lluvia_anual_mm").round(0)
    p["dias_fuertes_anio"] = idw(estaciones, p.geometry, "dias_fuertes_anio").round(1)
    p["zona_lluvia"] = pd.cut(p["lluvia_anual_mm"], [-np.inf, cortes[0], cortes[1], np.inf],
                              labels=etiquetas_zona(cortes)).astype(str)
    if antecedente:
        p["lluvia_60d_mm"] = idw(estaciones, p.geometry, "lluvia_60d_mm").round(0)
        p["normal_60d_mm"] = idw(estaciones, p.geometry, "normal_60d_mm").round(0)
        p["pct_normal_60d"] = (100 * p["lluvia_60d_mm"] / p["normal_60d_mm"]).round(0)
    return p


def etiquetas_zona(cortes):
    a, b = (f"{c:,.0f}".replace(",", ".") for c in cortes)
    return [f"Baja (< {a} mm)", f"Media ({a}–{b} mm)", f"Alta (≥ {b} mm)"]


def cargar_pluviometria(zona: gpd.GeoDataFrame):
    crudo = leer_series()
    serie, descartados, cobertura = control_calidad(crudo)
    est = metricas_estaciones(serie, cobertura)
    malla = superficie(est, zona)
    # Zonas de lluvia = terciles de área urbana según la superficie interpolada de los pluviómetros
    cortes = tuple(np.round(np.quantile(malla["lluvia_anual_mm"], [1 / 3, 2 / 3]), -1))
    malla["zona_lluvia"] = pd.cut(malla["lluvia_anual_mm"], [-np.inf, *cortes, np.inf],
                                  labels=etiquetas_zona(cortes)).astype(str)
    return serie, descartados, est, malla, cortes


# ---------------------------------------------------------------- análisis por evento
# Umbrales para comparar la lluvia antes de cada caída con la de un día cualquiera en el mismo sitio
UMBRALES_EVENTO = {
    "dia_10": ("lluvia_dia_mm", 10, "≥ 10 mm el día de la caída"),
    "dia_20": ("lluvia_dia_mm", 20, "≥ 20 mm el día de la caída"),
    "3d_20": ("lluvia_3d_mm", 20, "≥ 20 mm en los 3 días previos"),
    "30d_150": ("lluvia_30d_mm", 150, "≥ 150 mm en los 30 días previos"),
}
K_LOCAL = 3  # pluviómetros más cercanos que se promedian para la lluvia local


def _lluvia_local(S: pd.DataFrame, cols) -> pd.DataFrame:
    x = S.iloc[:, list(cols)].mean(axis=1)  # promedio de los K más cercanos con dato ese día
    return pd.DataFrame({"lluvia_dia_mm": x,
                         "lluvia_3d_mm": x.rolling(3, min_periods=3).sum(),
                         "lluvia_30d_mm": x.rolling(30, min_periods=27).sum()})


def analisis_eventos(volc: gpd.GeoDataFrame, serie: pd.DataFrame,
                     estaciones: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Para cada caída con fecha confiable dentro del periodo con lluvia diaria: lluvia local del día,
    de los 3 y 30 días previos y, como control, la fracción de días del periodo en que ese mismo sitio
    superó cada umbral (lo esperable si la lluvia no influyera)."""
    v = volc.copy()
    util = estaciones[estaciones["estacion_util"]].to_crs(CRS_METRICO)
    S = serie[list(util.index)]
    ini = S.index.min()
    fin = min(S.index.max(), v.loc[v["fecha_confiable"], "dia"].max())
    sel = v["fecha_confiable"] & v["dia"].between(ini, fin)
    v["en_periodo_eventos"] = sel
    for c in ["lluvia_dia_mm", "lluvia_3d_mm", "lluvia_30d_mm"] + [f"ctrl_{k}" for k in UMBRALES_EVENTO]:
        v[c] = np.nan
    if not sel.any():
        return v
    pts = v.loc[sel].to_crs(CRS_METRICO).geometry
    X = np.c_[util.geometry.x, util.geometry.y]
    D = np.hypot(pts.x.values[:, None] - X[:, 0], pts.y.values[:, None] - X[:, 1])
    vecinos = [tuple(sorted(f)) for f in np.argsort(D, axis=1)[:, :K_LOCAL]]
    cache = {}
    for idx, cols, dia in zip(pts.index, vecinos, v.loc[sel, "dia"]):
        if cols not in cache:
            L = _lluvia_local(S, cols)
            P = L.loc[ini:fin]
            ctrl = {k: (P[col].dropna() >= th).mean() for k, (col, th, _) in UMBRALES_EVENTO.items()}
            cache[cols] = (L, ctrl)
        L, ctrl = cache[cols]
        for c in ["lluvia_dia_mm", "lluvia_3d_mm", "lluvia_30d_mm"]:
            v.at[idx, c] = L.at[dia, c]
        for k, p in ctrl.items():
            v.at[idx, f"ctrl_{k}"] = p
    v.attrs["periodo_eventos"] = (ini, fin)
    return v
