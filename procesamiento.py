"""Carga, limpieza y cruce espacial del arbolado de Bogotá con la red de pluviómetros.

Fuentes (Datos Abiertos Bogotá – SDA / JBB):
  amenaza_volcamiento.geojson   árboles vivos en amenaza de volcamiento
  volcamientos.geojson          registro histórico de árboles caídos (2011 – sep. 2023)
La lluvia viene de la red de pluviómetros (ver pluviometria.py).
"""
from __future__ import annotations

import unicodedata
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import force_2d

DATA_DIR = Path(__file__).parent
CRS_GEO = 4686      # MAGNA-SIRGAS geográficas (CRS de origen de SDA)
CRS_METRICO = 3116  # MAGNA-SIRGAS / Colombia Bogotá (para áreas y distancias)
RADIO_VECINDAD_M = 100

LOCALIDADES = {
    "01": "Usaquén", "02": "Chapinero", "03": "Santa Fe", "04": "San Cristóbal",
    "05": "Usme", "06": "Tunjuelito", "07": "Bosa", "08": "Kennedy",
    "09": "Fontibón", "10": "Engativá", "11": "Suba", "12": "Barrios Unidos",
    "13": "Teusaquillo", "14": "Los Mártires", "15": "Antonio Nariño",
    "16": "Puente Aranda", "17": "La Candelaria", "18": "Rafael Uribe Uribe",
    "19": "Ciudad Bolívar", "20": "Sumapaz",
}

# Códigos de emplazamiento del Censo de Arbolado Urbano (SIGAU)
EMPLAZAMIENTOS = {
    "H2": "Rondas de quebradas", "H3": "Rondas de ríos", "H4": "Rondas de canales",
    "H5": "Rondas de humedales",
    "L1": "Parques metropolitanos", "L2": "Parques zonales", "L3": "Parques de barrio",
    "L4": "Plazas", "L5": "Plazoletas",
    "P1": "Franja de control ambiental",
    "U1": "Corredores férreos", "U2": "Espacio vehicular", "U3": "Separador blando angosto",
    "U4": "Separador blando ancho", "U5": "Separador mixto angosto",
    "U6": "Separador superficie dura", "U7": "Glorieta e intersección vial",
    "U8": "Orejas de puentes", "U9": "Árbol junto a ciclorruta", "U10": "Vías peatonales",
    "U11": "Andén sin zona verde", "U12": "Alameda", "U13": "Andén con zona verde angosta",
    "U14": "Andén con zona verde ancha", "U15": "Separador mixto ancho",
    "ZVA": "Zona verde ajardinada", "ZP": "Zonas internas en espacio privado",
}
GRUPOS_EMPLAZAMIENTO = {
    "H": "Rondas hídricas", "L": "Parques y plazas", "P": "Control ambiental",
    "U": "Vías y andenes", "Z": "Zonas verdes / privadas",
}
# Registros recientes traen solo el nombre del emplazamiento, sin código
NOMBRE_A_CODIGO_EMPL = {
    "anden zona verde ancha": "U14", "franja de control ambiental": "P1",
    "parque metropolitano": "L1", "parque de barrio": "L3", "ronda de canales": "H4",
    "anden zona verde angosta": "U13", "contenedor _anden sin zona verde": "U11",
    "via peatonal": "U10", "zonas internas": "ZP", "espacio vehicular": "U2",
    "plazoleta": "L5", "separador blando ancho": "U4", "separador blando angosto": "U3",
    "parque zonal": "L2", "ciclorutas": "U9", "ronda quebradas": "H2",
    "parque": "L",  # parque sin tipo: solo se conoce el grupo
}


def norm(texto) -> str:
    """Minúsculas, sin tildes ni espacios sobrantes (para emparejar catálogos)."""
    if texto is None or (isinstance(texto, float) and np.isnan(texto)):
        return ""
    s = unicodedata.normalize("NFKD", str(texto)).encode("ascii", "ignore").decode()
    return " ".join(s.lower().split())


_NOMBRE_A_LOC = {norm(v): k for k, v in LOCALIDADES.items()}
_NOMBRE_A_LOC.update({"martires": "14", "candelaria": "17", "santa fe": "03"})


def area_urbana(*capas: gpd.GeoDataFrame, margen_m=400) -> gpd.GeoDataFrame:
    """Contorno urbano aproximado: envolvente cóncava de los árboles registrados + margen.

    Reemplaza la capa de polígonos de precipitación 2024 (retirada por no coincidir con los
    pluviómetros) como máscara para la superficie de lluvia y el reparto de área en zonas.
    """
    pts = pd.concat([c.to_crs(CRS_METRICO).geometry for c in capas]).dropna()
    casco = shapely.concave_hull(shapely.MultiPoint(list(pts)), ratio=0.1).buffer(margen_m)
    return gpd.GeoDataFrame(geometry=[casco], crs=CRS_METRICO).to_crs(CRS_GEO)


def cargar_volcamientos() -> gpd.GeoDataFrame:
    v = gpd.read_file(DATA_DIR / "volcamientos.geojson")
    # Viene en 3D (z = altura) y EPSG:4979; MAGNA‑SIRGAS ≈ WGS84 a escala urbana
    v["geometry"] = force_2d(v.geometry)
    v = v.set_crs(CRS_GEO, allow_override=True)

    v["fecha"] = pd.to_datetime(v["fecha"], errors="coerce", utc=True)
    v["anio"] = pd.to_numeric(v["ano"], errors="coerce").astype("Int64")
    v["dia"] = v["fecha"].dt.tz_convert("America/Bogota").dt.tz_localize(None).dt.normalize()
    # Fechas no confiables: el año del registro contradice la fecha. Caso típico: 41 eventos de
    # 2013‑2018 cargados en lote con fecha 30/04/2023. Se excluyen de los análisis temporales.
    v["fecha_confiable"] = v["fecha"].dt.year.astype("Int64") == v["anio"]
    v["altura_m"] = pd.to_numeric(v["h"], errors="coerce").replace(0, np.nan)  # 0 = sin medición

    # Localidad: código oficial cuando existe, si no, a partir del nombre
    cod = v["loc_cod"].str.strip().str.zfill(2).where(v["loc_cod"].str.strip() != "")
    cod = cod.fillna(v["loc_nom"].map(lambda s: _NOMBRE_A_LOC.get(norm(s))))
    v["cod_localidad"] = cod
    v["localidad"] = cod.map(LOCALIDADES).fillna("Sin dato")

    # Especie: clave normalizada (sin tildes) para cruzar con el inventario en amenaza
    v["especie_clave"] = v["nombre_com"].map(norm)
    v["nombre_cientifico"] = v["nombre_cie"].str.strip()

    # Emplazamiento
    em = v["em_cod"].str.strip().replace({"": None, "N/A": None})
    em = em.fillna(v["em_nom"].map(lambda s: NOMBRE_A_CODIGO_EMPL.get(norm(s))))
    v["cod_emplazamiento"] = em
    v["emplazamiento"] = em.map(EMPLAZAMIENTOS).fillna(
        em.map(lambda c: "Parque (sin tipo)" if c == "L" else None)).fillna("Sin dato")
    v["grupo_emplazamiento"] = em.str[0].map(GRUPOS_EMPLAZAMIENTO).fillna("Sin dato")

    v = v[["OBJECTID", "cod_sigau", "evento_sir", "fecha", "dia", "fecha_confiable", "anio", "especie_clave", "nombre_com",
           "nombre_cientifico", "altura_m", "cod_localidad", "localidad", "barrio",
           "cod_emplazamiento", "emplazamiento", "grupo_emplazamiento", "situacion", "geometry"]]
    return v


def cargar_amenaza() -> gpd.GeoDataFrame:
    a = gpd.read_file(DATA_DIR / "amenaza_volcamiento.geojson")
    a["cod_localidad"] = a["Codigo_Localidad"].str.zfill(2)
    a["localidad"] = a["cod_localidad"].map(LOCALIDADES).fillna("Sin dato")
    a["especie_clave"] = a["Nombre_Esp"].map(norm)
    a["cod_emplazamiento"] = a["Tipo_Emplazamiento"].str.strip()
    a["emplazamiento"] = a["cod_emplazamiento"].map(EMPLAZAMIENTOS).fillna("Sin dato")
    a["grupo_emplazamiento"] = a["cod_emplazamiento"].str[0].map(GRUPOS_EMPLAZAMIENTO)
    a = a.rename(columns={"Codigo_Arbol": "codigo_arbol", "Nombre_Esp": "especie",
                          "Altura_Total": "altura_m", "Codigo_UPZ": "upz",
                          "Fecha_Actualizacion": "fecha_actualizacion",
                          "Latitud": "latitud", "Longitud": "longitud"})
    a = a[["codigo_arbol", "especie", "especie_clave", "altura_m", "cod_localidad", "localidad",
           "upz", "cod_emplazamiento", "emplazamiento", "grupo_emplazamiento",
           "fecha_actualizacion", "latitud", "longitud", "geometry"]]
    return a


def priorizar(amenaza: gpd.GeoDataFrame, volc: gpd.GeoDataFrame,
              malla: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Índice de prioridad 0‑100, transparente y reproducible.

    30 % altura del árbol (consecuencia de la caída)
    25 % lluvia media anual en el sitio, interpolada de los pluviómetros 2024‑2026
    25 % caídas históricas de su especie en la ciudad (fragilidad de la especie)
    20 % caídas históricas a menos de 100 m (condiciones locales: suelo, viento, obras)
    """
    a = amenaza.copy()
    caidas_especie = volc["especie_clave"].value_counts()
    a["caidas_especie"] = a["especie_clave"].map(caidas_especie).fillna(0).astype(int)

    am = a.to_crs(CRS_METRICO)
    vm = volc.to_crs(CRS_METRICO)
    buf = am[["geometry"]].copy()
    buf["geometry"] = buf.buffer(RADIO_VECINDAD_M)
    cerca = gpd.sjoin(vm[["geometry"]], buf, predicate="within")
    a["caidas_100m"] = cerca.groupby("index_right").size().reindex(a.index).fillna(0).astype(int)

    def esc(s: pd.Series, lo=None, hi=None) -> pd.Series:
        lo = s.min() if lo is None else lo
        hi = s.max() if hi is None else hi
        return ((s - lo) / (hi - lo)).clip(0, 1) if hi > lo else s * 0

    a["indice_prioridad"] = (100 * (
        0.30 * esc(a["altura_m"], 0)
        + 0.25 * esc(a["lluvia_anual_mm"], malla["lluvia_anual_mm"].min(), malla["lluvia_anual_mm"].max())
        + 0.25 * esc(a["caidas_especie"], 0)
        + 0.20 * esc(a["caidas_100m"], 0)
    )).round(1)
    a["nivel_prioridad"] = pd.cut(a["indice_prioridad"], [-1, 40, 60, 101],
                                  labels=["Baja", "Media", "Alta"]).astype(str)

    # Control de calidad: árboles del inventario "en amenaza" que ya figuran como volcados
    caidos = volc.dropna(subset=["fecha"]).groupby("cod_sigau")["fecha"].max()
    a["fecha_volcamiento_registrado"] = a["codigo_arbol"].map(caidos)
    a["alerta"] = np.where(a["fecha_volcamiento_registrado"].notna(),
                           "Ya figura como volcado: actualizar inventario", "")
    a["anios_sin_actualizar"] = ((pd.Timestamp.now(tz="UTC") - a["fecha_actualizacion"])
                                 .dt.days / 365.25).round(1)
    return a.sort_values("indice_prioridad", ascending=False)


def cargar_todo() -> dict:
    from pluviometria import analisis_eventos, asignar_pluviometria, cargar_pluviometria

    volc = cargar_volcamientos()
    amenaza = cargar_amenaza()
    zona = area_urbana(volc, amenaza)
    # Nombre de especie legible para volcamientos: la grafía con tildes del inventario si coincide
    legible = dict(zip(amenaza["especie_clave"], amenaza["especie"]))
    volc["especie"] = volc["especie_clave"].map(legible).fillna(volc["nombre_com"].str.strip())

    serie, descartados, estaciones, malla, cortes = cargar_pluviometria(zona)
    volc = asignar_pluviometria(volc, estaciones, cortes)
    volc = analisis_eventos(volc, serie, estaciones)
    amenaza = asignar_pluviometria(amenaza, estaciones, cortes, antecedente=True)
    amenaza = priorizar(amenaza, volc, malla)
    return dict(zona=zona, volc=volc, amenaza=amenaza, serie=serie, descartados=descartados,
                estaciones=estaciones, malla=malla, cortes=cortes)


# ---------------------------------------------------------------- pluviómetros (tiempo cuasi real)
DIST_MAX_PLUVIO_M = 3000  # más lejos que esto, la lectura no se considera representativa


def cargar_pluviometros(fuente=None) -> gpd.GeoDataFrame:
    """Red de pluviómetros: acumulado del día en curso (vista dinámica, datos crudos sin validar).

    `fuente` puede ser una URL del servicio o una ruta; por defecto el archivo local descargado.
    """
    import json
    import urllib.request

    fuente = fuente or DATA_DIR / "ServletTipoSensores.json"
    if str(fuente).startswith("http"):
        with urllib.request.urlopen(str(fuente), timeout=20) as r:
            crudo = json.load(r)
    else:
        crudo = json.loads(Path(fuente).read_text(encoding="utf-8"))
    d = pd.DataFrame(crudo["TipoSensores"])
    d = d[d["TIPOSENSOR"].str.lower().str.startswith("pluvio")]
    d["fecha_lectura"] = pd.to_datetime(d["FECHALECTURA"].str[:19], errors="coerce")
    ultima = d["fecha_lectura"].max()
    # Solo cuentan las estaciones que transmitieron el mismo día de la lectura más reciente
    d["transmite_hoy"] = d["fecha_lectura"].dt.date == ultima.date()
    d["lluvia_hoy_mm"] = pd.to_numeric(d["ACUMULADODIA"], errors="coerce").where(d["transmite_hoy"])
    d["cod_localidad"] = d["LOCALIDAD"].map(lambda s: _NOMBRE_A_LOC.get(norm(s)))
    d["localidad"] = d["cod_localidad"].map(LOCALIDADES).fillna(d["LOCALIDAD"].str.title())
    g = gpd.GeoDataFrame(
        d.rename(columns={"ESTACION": "estacion"})[
            ["estacion", "localidad", "lluvia_hoy_mm", "fecha_lectura", "transmite_hoy"]],
        geometry=gpd.points_from_xy(d["LONGITUD"], d["LATITUD"]), crs=CRS_GEO)
    g.attrs["ultima_lectura"] = ultima
    return g


def asignar_lluvia_hoy(amenaza: gpd.GeoDataFrame, pluvio: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Pluviómetro activo más cercano a cada árbol, su acumulado del día y la distancia."""
    activos = pluvio[pluvio["transmite_hoy"]].to_crs(CRS_METRICO)
    cols = ["pluviometro_cercano", "lluvia_hoy_mm", "dist_pluviometro_km"]
    a = amenaza.drop(columns=[c for c in cols if c in amenaza], errors="ignore")
    j = gpd.sjoin_nearest(a.to_crs(CRS_METRICO), activos[["estacion", "lluvia_hoy_mm", "geometry"]],
                          how="left", distance_col="dist_m")
    j = j[~j.index.duplicated()]
    a["pluviometro_cercano"] = j["estacion"]
    a["dist_pluviometro_km"] = (j["dist_m"] / 1000).round(2)
    a["lluvia_hoy_mm"] = j["lluvia_hoy_mm"].where(j["dist_m"] <= DIST_MAX_PLUVIO_M)
    return a
