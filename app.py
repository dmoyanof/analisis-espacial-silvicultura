"""Tablero ejecutivo: riesgo de volcamiento del arbolado urbano de Bogotá vs. lluvia."""
import os

import folium
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
from folium.plugins import HeatMap
from streamlit_folium import st_folium

from pluviometria import (MAX_DIARIO_MM, MIN_COBERTURA, UMBRAL_DIA_FUERTE, UMBRALES_EVENTO,
                          VENTANA_ANTECEDENTE)
from pathlib import Path

from procesamiento import (DIST_MAX_PLUVIO_M, RADIO_VECINDAD_M, asignar_lluvia_hoy,
                           cargar_pluviometros, cargar_todo)

st.set_page_config(page_title="Riesgo de volcamiento · Arbolado Bogotá", page_icon="🌳",
                   layout="wide")

# Paleta (modo oscuro): cada capa conserva su color en mapa y gráficas
C_VOLC = "#00a888"      # volcamientos históricos (aqua)
C_AMENAZA = "#e76624"   # árboles en amenaza (naranja)
C_AREA = "#6b6b6b"      # referencia neutra (área)
C_LLUVIA = "#338ced"    # lluvia (azul)
RAMPA_LLUVIA = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac"]  # azul secuencial
CAT_EMPL = ["#338ced", "#d28e05", "#e24d8b", "#9887ef", "#0aac23"]  # validado CVD (modo oscuro)
MESES = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"]


def fmt(n, dec=0):
    return f"{n:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


BASE = Path(__file__).parent
URL_SAB = "https://app.sab.gov.co//sab/ServletTipoSensores?idtiposensor=5"


def firma_datos() -> tuple:
    """Nombre, tamaño y fecha de modificación de los archivos de datos. Al cambiar (p. ej., tras el
    commit automático de GitHub Actions), la caché se invalida y el tablero recalcula."""
    archivos = [*BASE.glob("*.geojson"), BASE / "ServletTipoSensores.json",
                *(BASE / "Precipitacion_diaria").rglob("*.xls"),
                *(BASE / "Precipitacion_diaria").glob("*.csv")]
    return tuple(sorted((str(f.relative_to(BASE)), f.stat().st_size, f.stat().st_mtime_ns)
                        for f in archivos if f.exists()))


@st.cache_data(show_spinner="Cargando y cruzando capas geográficas y pluviometría…")
def datos(firma: tuple):
    return cargar_todo()


@st.cache_data(ttl=600, show_spinner="Consultando pluviómetros…")
def pluviometros(firma: tuple):
    """Servicio del SAB en tiempo real (o PLUVIOMETROS_URL); si falla, la última foto del repositorio."""
    url = os.environ.get("PLUVIOMETROS_URL")
    try:
        url = url or st.secrets.get("PLUVIOMETROS_URL")
    except Exception:  # sin secrets.toml
        pass
    url = url or URL_SAB
    if url:
        try:
            return cargar_pluviometros(url), "servicio en línea"
        except Exception as e:  # el servicio cae: usar la última foto descargada
            return cargar_pluviometros(), f"archivo local (falló el servicio: {type(e).__name__})"
    return cargar_pluviometros(), "archivo local ServletTipoSensores.json"


FIRMA = firma_datos()
D = datos(FIRMA)
zona_urbana, volc, malla, estaciones, serie = D["zona"], D["volc"], D["malla"], D["estaciones"], D["serie"]
pluvio, fuente_pluvio = pluviometros(FIRMA)
amenaza = asignar_lluvia_hoy(D["amenaza"], pluvio)
ultima_lectura = pluvio.attrs["ultima_lectura"]
zonas_orden = sorted(malla["zona_lluvia"].unique(),
                     key=lambda z: ["Baja", "Media", "Alta"].index(z.split(" ")[0]))
ZONA_ALTA = zonas_orden[-1]
COLOR_ZONA = dict(zip(zonas_orden, [RAMPA_LLUVIA[1], RAMPA_LLUVIA[3], RAMPA_LLUVIA[5]]))
fin_serie, ini_60d = estaciones.attrs["fecha_fin"], estaciones.attrs["fecha_ini_60d"]
PER = f"{serie.index.min().year}‑{fin_serie.year}"  # periodo de la lluvia diaria
ini_ev, fin_ev = volc.attrs["periodo_eventos"]

# ---------------------------------------------------------------- filtros
with st.sidebar:
    st.header("Filtros")
    locs = sorted(set(volc["localidad"]) | set(amenaza["localidad"]) - {"Sin dato"})
    f_loc = st.multiselect("Localidad", locs, placeholder="Todas")
    especies_top = volc["especie"].value_counts().index.tolist()
    especies = list(dict.fromkeys(list(amenaza["especie"].unique()) + especies_top))
    f_esp = st.multiselect("Especie", especies, placeholder="Todas")
    f_zona = st.multiselect(f"Zona de lluvia (media anual {PER})", zonas_orden, placeholder="Todas",
                            help="Terciles del área urbana según la lluvia media anual interpolada "
                                 "de la red de pluviómetros.")
    anios = volc["anio"].dropna().astype(int)
    f_anios = st.slider("Años de volcamientos", int(anios.min()), int(anios.max()),
                        (int(anios.min()), int(anios.max())))
    st.divider()
    st.header("Lluvia de hoy")
    umbral_hoy = st.slider("Umbral de lluvia fuerte (mm acumulados hoy)", 1, 40, 10,
                           help="Criterio operativo ajustable, no un umbral oficial. Se compara con "
                                "el pluviómetro activo más cercano a cada árbol (máx. "
                                f"{DIST_MAX_PLUVIO_M / 1000:.0f} km).")


def filtrar(df, con_anio=False):
    m = pd.Series(True, index=df.index)
    if f_loc:
        m &= df["localidad"].isin(f_loc)
    if f_esp:
        m &= df["especie"].isin(f_esp)
    if f_zona:
        m &= df["zona_lluvia"].isin(f_zona)
    if con_anio:
        m &= df["anio"].between(*f_anios)
    return df[m]


v = filtrar(volc, con_anio=True)
a = filtrar(amenaza)

# ---------------------------------------------------------------- encabezado y KPIs
st.title("Riesgo de volcamiento del arbolado urbano · Bogotá")
st.caption("Fuentes: Datos Abiertos Bogotá (SDA / Jardín Botánico): árboles en amenaza y volcamientos "
           f"2011 – {fin_ev:%m/%Y}. Red de pluviómetros de Bogotá: lluvia diaria "
           f"{serie.index.min():%m/%Y}–{fin_serie:%m/%Y} (datos crudos, depurados aquí) y lectura del día.")

k1, k2, k3, k4 = st.columns(4)
k1.metric("Árboles en amenaza preventiva", fmt(len(a)),
          help="Inventario oficial de árboles vivos en amenaza de volcamiento o falla.")
k1.caption(f"{(a['nivel_prioridad'] == 'Alta').sum()} con prioridad alta")
k2.metric("Volcamientos históricos", fmt(len(v)),
          help="Árboles caídos registrados en el periodo seleccionado.")
k2.caption(f"Registrados entre {f_anios[0]} y {f_anios[1]}")
if len(v):
    top_esp = v["especie"].value_counts()
    k3.metric("Especie más vulnerable", top_esp.index[0].split(",")[0],
              help=f"{top_esp.index[0]}: especie con más volcamientos registrados en la selección.")
    k3.caption(f"{fmt(top_esp.iloc[0])} caídas · {top_esp.iloc[0] / len(v):.0%} del total")
else:
    k3.metric("Especie más vulnerable", "—")
pct_alta = (a["zona_lluvia"] == ZONA_ALTA).mean() if len(a) else 0
area_alta = (malla["zona_lluvia"] == ZONA_ALTA).mean()
k4.metric("Amenaza en zonas de alta lluvia", f"{pct_alta:.0%}",
          help=f"Árboles en amenaza en la zona {ZONA_ALTA}: tercio más lluvioso de la ciudad según "
               f"los pluviómetros {PER}.")
k4.caption(f"Esa zona ocupa el {area_alta:.0%} del área urbana")

n_alerta = (amenaza["alerta"] != "").sum()
if n_alerta:
    fila = amenaza[amenaza["alerta"] != ""].iloc[0]
    st.warning(
        f"**Calidad del inventario:** {n_alerta} árbol del listado en amenaza "
        f"(código {fila.codigo_arbol}, {fila.especie}, {fila.localidad}) ya figura como volcado el "
        f"{fila.fecha_volcamiento_registrado:%d/%m/%Y}. Además, la mediana de antigüedad del "
        f"inventario es de {amenaza['anios_sin_actualizar'].median():.0f} años.", icon="⚠️")

# ---------------------------------------------------------------- condición actual
activos = pluvio[pluvio["transmite_hoy"]]
st.subheader("Condición actual de lluvia")
d1, d2, d3, d4 = st.columns(4)
if len(activos) and activos["lluvia_hoy_mm"].max() > 0:
    top = activos.loc[activos["lluvia_hoy_mm"].idxmax()]
    d1.metric("Máximo acumulado hoy", f"{fmt(top.lluvia_hoy_mm, 1)} mm")
    d1.caption(f"{top.estacion} · {top.localidad} · {ultima_lectura:%d/%m %H:%M}")
else:
    d1.metric("Máximo acumulado hoy", "0 mm")
d2.metric("Pluviómetros con lluvia hoy", f"{(activos['lluvia_hoy_mm'] > 0).sum()} de {len(activos)}")
d2.caption(", ".join(activos.loc[activos["lluvia_hoy_mm"] > 0, "localidad"].value_counts().index[:4])
           or "Sin lluvia registrada")
en_alerta = a[a["lluvia_hoy_mm"] >= umbral_hoy]
d3.metric(f"Árboles en amenaza con ≥ {umbral_hoy} mm hoy", len(en_alerta))
if len(en_alerta):
    d3.caption(" · ".join(f"{r.especie.split(',')[0]} ({r.localidad})" for r in en_alerta.itertuples()))
pct60 = a["pct_normal_60d"].median() if len(a) else np.nan
d4.metric(f"Lluvia últimos {VENTANA_ANTECEDENTE} días vs. normal", f"{pct60:.0f} %"
          if pd.notna(pct60) else "—",
          help="Mediana en los sitios de los árboles en amenaza. 'Normal' = misma ventana de fechas "
               "en los tres años anteriores (2023‑2025). La lluvia acumulada de dos meses "
               "es la que mejor sigue el ciclo anual de caídas.")
d4.caption(f"{ini_60d:%d/%m} – {fin_serie:%d/%m/%Y}: suelo "
           + ("más seco" if pct60 < 90 else "más húmedo" if pct60 > 110 else "similar")
           + " que en años anteriores" if pd.notna(pct60) else "")
edad_h = (pd.Timestamp.now() - ultima_lectura).total_seconds() / 3600
st.caption(f"Lectura del día: {fuente_pluvio}, {len(activos)} de {len(pluvio)} pluviómetros transmitiendo. "
           "Datos crudos sin validar."
           + (f" **La lectura tiene {edad_h:.0f} h: no refleja la condición actual.**" if edad_h > 3 else ""))

# ---------------------------------------------------------------- mapa
st.subheader("Mapa multicapa")
st.caption("Use el control de capas (esquina superior derecha) para prender o apagar cada capa. "
           "Árboles con anillo claro = lluvia fuerte hoy en su pluviómetro más cercano.")


def construir_mapa(v, a):
    m = folium.Map(location=[4.65, -74.1], zoom_start=11, tiles=None,
                   prefer_canvas=True, control_scale=True)
    esri = "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/{}/MapServer/tile/{{z}}/{{y}}/{{x}}"
    folium.TileLayer(esri.format("World_Dark_Gray_Base"), attr="Esri, HERE, Garmin, © OpenStreetMap",
                     name="Mapa base oscuro", control=False, max_zoom=16).add_to(m)
    folium.TileLayer(esri.format("World_Dark_Gray_Reference"), attr="Esri", name="Nombres de calles",
                     overlay=True, control=True, max_zoom=16).add_to(m)

    # Superficie de lluvia media anual interpolada de los pluviómetros (celdas de 500 m)
    lo, hi = malla["lluvia_anual_mm"].min(), malla["lluvia_anual_mm"].max()
    rampa = RAMPA_LLUVIA

    def color_celda(mm):
        i = int((mm - lo) / (hi - lo + 1e-9) * len(rampa))
        return rampa[min(i, len(rampa) - 1)]

    folium.GeoJson(
        malla[["lluvia_anual_mm", "dias_fuertes_anio", "zona_lluvia", "geometry"]].round(1),
        name=f"Lluvia media anual {PER} (pluviómetros)",
        style_function=lambda f: {"fillColor": color_celda(f["properties"]["lluvia_anual_mm"]),
                                  "color": None, "weight": 0, "fillOpacity": 0.45},
        tooltip=folium.GeoJsonTooltip(["lluvia_anual_mm", "dias_fuertes_anio", "zona_lluvia"],
                                      aliases=["Lluvia media anual (mm)",
                                               f"Días ≥ {UMBRAL_DIA_FUERTE} mm por año", "Zona"]),
    ).add_to(m)
    folium.GeoJson(
        zona_urbana, name="Contorno urbano aproximado", show=False,
        style_function=lambda f: {"fillOpacity": 0, "color": "#9c9c9c", "weight": 1, "dashArray": "4"},
    ).add_to(m)

    pts = v.dropna(subset=["geometry"])
    if len(pts):
        HeatMap(list(zip(pts.geometry.y, pts.geometry.x)), name="Densidad de volcamientos (calor)",
                radius=12, blur=15, show=False,
                gradient={0.2: "#004d3f", 0.5: "#00a888", 1: "#b8fff0"}).add_to(m)

    fg_v = folium.FeatureGroup(name=f"Volcamientos históricos ({fmt(len(v))})")
    vv = v[["especie", "fecha", "localidad", "emplazamiento", "zona_lluvia", "geometry"]].copy()
    vv["fecha"] = vv["fecha"].dt.strftime("%Y-%m-%d")
    if len(vv):
        folium.GeoJson(
            vv, marker=folium.CircleMarker(radius=2, color=C_VOLC, fill=True, fill_opacity=0.55,
                                           weight=0),
            tooltip=folium.GeoJsonTooltip(["especie", "fecha", "localidad", "emplazamiento",
                                           "zona_lluvia"],
                                          aliases=["Especie", "Fecha", "Localidad", "Emplazamiento",
                                                   "Zona de lluvia"]),
        ).add_to(fg_v)
    fg_v.add_to(m)

    fg_p = folium.FeatureGroup(name=f"Lluvia hoy · pluviómetros ({len(activos)} activos)")
    clima = estaciones["lluvia_anual_mm"]
    for r in pluvio.itertuples():
        mm = r.lluvia_hoy_mm
        if not r.transmite_hoy:
            estilo_p = dict(radius=5, color="#6b6b6b", weight=1.5, dash_array="3", fill=False)
            txt = f"sin transmisión hoy (última {r.fecha_lectura:%d/%m %H:%M})"
        elif mm > 0:
            estilo_p = dict(radius=5 + 2.2 * mm ** 0.5, color="#cce3fd", weight=1.5, fill=True,
                            fill_color=C_LLUVIA, fill_opacity=0.75)
            txt = f"<b>{mm:.1f} mm</b> acumulados hoy"
        else:
            estilo_p = dict(radius=4, color="#6aabf1", weight=1.5, fill=False)
            txt = "0 mm hoy"
        if r.estacion in clima.index and pd.notna(clima[r.estacion]):
            txt += f"<br>Media anual {PER}: {fmt(clima[r.estacion])} mm"
        folium.CircleMarker([r.geometry.y, r.geometry.x],
                            tooltip=f"<b>{r.estacion}</b><br>{r.localidad}<br>{txt}",
                            **estilo_p).add_to(fg_p)
    fg_p.add_to(m)

    fg_a = folium.FeatureGroup(name=f"Árboles en amenaza ({len(a)})")
    for _, r in a.iterrows():
        alerta_hoy = pd.notna(r.lluvia_hoy_mm) and r.lluvia_hoy_mm >= umbral_hoy
        folium.CircleMarker(
            [r.geometry.y, r.geometry.x], radius=8 if alerta_hoy else 7,
            color="#cce3fd" if alerta_hoy else "#141414", weight=3 if alerta_hoy else 2,
            fill=True, fill_color=C_AMENAZA, fill_opacity=1,
            tooltip=(f"<b>{r.especie}</b><br>Código {r.codigo_arbol}<br>"
                     f"Altura {r.altura_m:.1f} m · {r.emplazamiento}<br>"
                     f"{r.localidad} · lluvia media {fmt(r.lluvia_anual_mm)} mm/año<br>"
                     f"Últimos {VENTANA_ANTECEDENTE} días: {fmt(r.lluvia_60d_mm)} mm "
                     f"({r.pct_normal_60d:.0f} % de lo normal)<br>"
                     f"Prioridad <b>{r.indice_prioridad:.0f}</b> ({r.nivel_prioridad})<br>"
                     + (f"Lluvia hoy: <b>{r.lluvia_hoy_mm:.1f} mm</b> ({r.pluviometro_cercano}, "
                        f"{r.dist_pluviometro_km:.1f} km)" if pd.notna(r.lluvia_hoy_mm)
                        else "Lluvia hoy: sin pluviómetro cercano")
                     + ("<br><b>🌧 Lluvia fuerte hoy</b>" if alerta_hoy else "")
                     + (f"<br><b>⚠ {r.alerta}</b>" if r.alerta else "")),
        ).add_to(fg_a)
    fg_a.add_to(m)
    folium.LayerControl(collapsed=False).add_to(m)
    return m


st_folium(construir_mapa(v, a), height=560, use_container_width=True, returned_objects=[])

# ---------------------------------------------------------------- correlaciones
# Gráficas autocontenidas en oscuro: fondo opaco y colores de texto explícitos, y se muestran con
# theme=None para que Streamlit no les aplique el tema del navegador. Así siguen legibles aunque la
# página llegara a mostrarse en claro.
FONDO = "#141414"        # = theme.backgroundColor en .streamlit/config.toml
TEXTO = "#efefef"        # títulos, leyendas, etiquetas (contraste 16:1 sobre FONDO)
TEXTO_EJES = "#c8c8c8"   # números y títulos de ejes (contraste 11:1)
LAYOUT = dict(template="plotly_dark", paper_bgcolor=FONDO, plot_bgcolor=FONDO,
              font=dict(color=TEXTO, size=13), margin=dict(l=10, r=10, t=95, b=10),
              barcornerradius=4, bargap=0.25, bargroupgap=0.08,
              legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, title=None,
                          bgcolor="rgba(0,0,0,0)", font=dict(color=TEXTO)),
              title=dict(y=0.97, yanchor="top", x=0.01, xanchor="left", font=dict(color=TEXTO)),
              hoverlabel=dict(bgcolor="#262626", bordercolor="#5a5a5a", font=dict(color=TEXTO)))


def estilo(fig, **kw):
    fig.update_layout(**{**LAYOUT, **kw})
    ejes = dict(gridcolor="#2a2a2a", zeroline=False, linecolor="#3a3a3a", color=TEXTO_EJES,
                tickfont=dict(color=TEXTO_EJES), title_font=dict(color=TEXTO_EJES))
    fig.update_xaxes(**ejes)
    fig.update_yaxes(**ejes)
    fig.update_annotations(font_color=TEXTO)  # subtítulos de make_subplots
    return fig


def mostrar(fig, **kw):
    """Muestra una figura Plotly con el estilo oscuro propio, sin heredar el tema de Streamlit."""
    st.plotly_chart(estilo(fig, **kw), theme=None)


serie_util = serie[[e for e in estaciones.index[estaciones["estacion_util"]]]]
red_diaria = serie_util.mean(axis=1)   # lluvia diaria media de la red
red_mensual = red_diaria.resample("MS").sum(min_count=20)
clim_mes = red_mensual.groupby(red_mensual.index.month).mean()

st.subheader("Análisis de correlaciones")
tab1, tab2, tab3, tab4, tab5 = st.tabs(["Lluvia vs. volcamientos", "Especies críticas",
                                        "Localidad y emplazamiento", "Calidad de datos", "Hallazgos"])

with tab1:
    c1, c2 = st.columns(2)
    area = malla["zona_lluvia"].value_counts(normalize=True) * 100
    sh = pd.DataFrame({
        "% del área urbana": area,
        "% de volcamientos": v["zona_lluvia"].value_counts(normalize=True) * 100,
        "% de árboles en amenaza": a["zona_lluvia"].value_counts(normalize=True) * 100,
    }).reindex(zonas_orden).fillna(0).rename_axis("zona").reset_index().melt(
        "zona", var_name="capa", value_name="pct")
    with c1:
        fig = px.bar(sh, x="zona", y="pct", color="capa", barmode="group",
                     category_orders={"zona": zonas_orden},
                     color_discrete_map={"% del área urbana": C_AREA, "% de volcamientos": C_VOLC,
                                         "% de árboles en amenaza": C_AMENAZA},
                     labels={"zona": f"Lluvia media anual {PER}", "pct": "% del total"},
                     title="¿Se concentran las caídas donde más llueve?")
        fig.update_traces(hovertemplate="%{x}<br>%{y:.1f}%<extra>%{fullData.name}</extra>")
        mostrar(fig)
        st.caption("Cada zona ocupa un tercio del área urbana. Si la lluvia no importara, la barra "
                   "aqua igualaría a la gris en las tres.")
    with c2:
        km2 = malla.to_crs(3116).assign(a=lambda d: d.area / 1e6).groupby("zona_lluvia")["a"].sum()
        dens = (v["zona_lluvia"].value_counts().reindex(zonas_orden).fillna(0) / km2.reindex(zonas_orden))
        d = pd.DataFrame({"zona": zonas_orden, "densidad": dens.values,
                          "n": v["zona_lluvia"].value_counts().reindex(zonas_orden).fillna(0).values,
                          "km2": km2.reindex(zonas_orden).values})
        fig = px.bar(d, x="zona", y="densidad", color="zona", color_discrete_map=COLOR_ZONA,
                     category_orders={"zona": zonas_orden}, custom_data=["n", "km2"],
                     labels={"zona": f"Lluvia media anual {PER}", "densidad": "Caídas por km²"},
                     title="Volcamientos por km² según zona de lluvia")
        fig.update_traces(hovertemplate="%{x}<br><b>%{y:.1f}</b> caídas/km²<br>"
                          "%{customdata[0]:.0f} caídas en %{customdata[1]:.0f} km²<extra></extra>")
        mostrar(fig, showlegend=False)
        st.caption("Ojo: la zona alta coincide con el nororiente (Suba, Usaquén, Chapinero), donde "
                   "también hay más árboles y más reportes. Sin censo de arbolado no se puede "
                   "separar el efecto de la lluvia del de la densidad de árboles.")

    # Estacionalidad: ambos como % del total anual (misma escala, sin doble eje)
    fv = v[v["fecha_confiable"]]["dia"].dt.month.value_counts().reindex(range(1, 13), fill_value=0)
    p2 = clim_mes + np.roll(clim_mes.values, 1)
    est_df = pd.DataFrame({"mes": MESES,
                           "Volcamientos (2011‑2023)": 100 * fv.values / max(fv.sum(), 1),
                           f"Lluvia del mes ({PER})": 100 * clim_mes.values / clim_mes.sum(),
                           "Lluvia del mes + mes anterior": 100 * p2.values / p2.sum()})
    r1 = np.corrcoef(fv.values, clim_mes.values)[0, 1] if fv.sum() else np.nan
    r2 = np.corrcoef(fv.values, p2.values)[0, 1] if fv.sum() else np.nan
    fig = go.Figure()
    for col, color, dash in [("Volcamientos (2011‑2023)", C_VOLC, None),
                             (f"Lluvia del mes ({PER})", RAMPA_LLUVIA[3], None),
                             ("Lluvia del mes + mes anterior", RAMPA_LLUVIA[1], "dot")]:
        fig.add_scatter(x=est_df["mes"], y=est_df[col], name=col, mode="lines+markers",
                        line=dict(color=color, width=2, dash=dash), marker=dict(size=8),
                        hovertemplate="%{x}: %{y:.1f}% del total anual<extra>" + col + "</extra>")
    fig.update_layout(title="Ciclo anual: volcamientos vs. lluvia (% del total anual)",
                      yaxis_title="% del total anual", hovermode="x unified")
    mostrar(fig)
    st.caption(f"Correlación mensual de las caídas con la lluvia del mes: r = {r1:.2f}; con la lluvia "
               f"del mes + el anterior: r = {r2:.2f} (n = 12 meses). Periodos distintos: las caídas son "
               f"2011‑2023 y la lluvia {PER}: se comparan ciclos típicos. La relación evento a evento "
               "está en la sección siguiente.")

    rm = red_mensual.dropna().reset_index()
    rm.columns = ["mes", "mm"]
    fig = px.bar(rm, x="mes", y="mm", color_discrete_sequence=[C_LLUVIA],
                 labels={"mes": "", "mm": "mm (promedio de la red)"},
                 title="Lluvia mensual promedio de la red de pluviómetros")
    fig.update_traces(hovertemplate="%{x|%b %Y}: <b>%{y:.0f} mm</b><extra></extra>")
    mostrar(fig, showlegend=False, height=360)

    # ---- Evento a evento: periodo en que coinciden caídas (fecha confiable) y lluvia diaria
    st.markdown(f"#### Evento a evento: {ini_ev:%d/%m/%Y} – {fin_ev:%d/%m/%Y}")
    ev = v[v["en_periodo_eventos"]]
    st.caption(f"{fmt(len(ev))} caídas con fecha confiable en el periodo en que también hay lluvia diaria. "
               f"Lluvia local = promedio de los 3 pluviómetros válidos más cercanos a cada caída.")
    if len(ev) >= 10:
        c1, c2 = st.columns(2)
        with c1:
            filas = []
            for k, (col, th, etiqueta) in UMBRALES_EVENTO.items():
                x = ev[[col, f"ctrl_{k}"]].dropna()
                if len(x):
                    filas += [dict(umbral=etiqueta, serie="% de caídas", pct=100 * (x[col] >= th).mean(),
                                   n=len(x)),
                              dict(umbral=etiqueta, serie="% de días (mismo sitio)", pct=100 * x[f"ctrl_{k}"].mean(),
                                   n=len(x))]
            d = pd.DataFrame(filas)
            fig = px.bar(d, y="umbral", x="pct", color="serie", barmode="group", orientation="h",
                         color_discrete_map={"% de caídas": C_VOLC, "% de días (mismo sitio)": C_AREA},
                         category_orders={"umbral": [u[2] for u in UMBRALES_EVENTO.values()][::-1]},
                         custom_data=["n"], labels={"umbral": "", "pct": "%"},
                         title="¿Llovió más de lo normal antes de cada caída?")
            fig.update_traces(hovertemplate="%{y}<br><b>%{x:.1f}%</b> (n = %{customdata[0]})"
                                            "<extra>%{fullData.name}</extra>")
            mostrar(fig, height=380)
            st.caption("Gris: fracción de días del periodo en que el mismo sitio superó el umbral (lo "
                       "esperable si la lluvia no influyera). Aqua: fracción de caídas que ocurrieron así.")
        with c2:
            per = pd.date_range(ini_ev, fin_ev)
            cnt = ev.groupby("dia").size().reindex(per, fill_value=0)
            r3 = red_diaria.rolling(3, min_periods=3).sum().reindex(per)
            clases = pd.cut(r3, [-1, 2, 10, 25, 1000], labels=["< 2 mm", "2–10 mm", "10–25 mm", "> 25 mm"])
            d = cnt.groupby(clases, observed=True).agg(["mean", "size"]).reset_index()
            d.columns = ["clase", "media", "dias"]
            fig = px.bar(d, x="clase", y="media", color_discrete_sequence=[C_VOLC], custom_data=["dias"],
                         labels={"clase": "Lluvia de la ciudad en los 3 días previos",
                                 "media": "Caídas por día (promedio)"},
                         title="Caídas por día según la lluvia de los 3 días previos")
            fig.update_traces(hovertemplate="%{x}: <b>%{y:.1f}</b> caídas/día<br>%{customdata[0]} días"
                                            "<extra></extra>")
            mostrar(fig, showlegend=False, height=380)
            st.caption("Lluvia de la ciudad = promedio diario de la red de pluviómetros válidos.")

        from plotly.subplots import make_subplots
        fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08,
                            subplot_titles=("Caídas registradas por día", "Lluvia diaria promedio de la red (mm)"))
        fig.add_bar(x=cnt.index, y=cnt.values, marker_color=C_VOLC, name="Caídas", row=1, col=1,
                    hovertemplate="%{x|%d/%m/%Y}: <b>%{y}</b> caídas<extra></extra>")
        fig.add_bar(x=per, y=red_diaria.reindex(per).values, marker_color=C_LLUVIA, name="Lluvia", row=2, col=1,
                    hovertemplate="%{x|%d/%m/%Y}: <b>%{y:.1f} mm</b><extra></extra>")
        fig.update_layout(title="Serie diaria: caídas y lluvia", barcornerradius=1, bargap=0.1)
        fig.update_annotations(font_size=12, x=0, xanchor="left")
        mostrar(fig, showlegend=False, height=460)
    else:
        st.info("La selección actual tiene muy pocas caídas en el periodo con lluvia diaria.")

with tab2:
    n_top = st.slider("Número de especies", 5, 15, 10)
    cv = v["especie"].value_counts()
    ca = a["especie"].value_counts()
    sel = list(dict.fromkeys(list(cv.index[:n_top]) + list(ca.index)))
    d = pd.DataFrame({"especie": sel,
                      "Volcamientos históricos": cv.reindex(sel).fillna(0).values,
                      "Amenaza preventiva": ca.reindex(sel).fillna(0).values})
    d["pv"] = d["Volcamientos históricos"] / max(len(v), 1) * 100
    d["pa"] = d["Amenaza preventiva"] / max(len(a), 1) * 100
    d = d.sort_values("pv")
    fig = go.Figure()
    fig.add_bar(y=d["especie"], x=d["pv"], orientation="h", name="% de volcamientos históricos",
                marker_color=C_VOLC, customdata=d["Volcamientos históricos"],
                hovertemplate="%{y}<br>%{x:.1f}% de las caídas (%{customdata:.0f})<extra></extra>")
    fig.add_bar(y=d["especie"], x=d["pa"], orientation="h", name="% de árboles en amenaza",
                marker_color=C_AMENAZA, customdata=d["Amenaza preventiva"],
                hovertemplate="%{y}<br>%{x:.1f}% del inventario en amenaza (%{customdata:.0f})"
                              "<extra></extra>")
    fig.update_layout(barmode="group", xaxis_title="% del total de cada capa", yaxis_title=None,
                      title="Especies críticas: caídas reales vs. vigilancia preventiva",
                      height=max(420, 34 * len(d)))
    mostrar(fig)
    st.caption("Especies con barra aqua y sin barra naranja se caen con frecuencia pero no están en "
               "el inventario de amenaza: posibles vacíos de vigilancia.")

    alt = v.dropna(subset=["altura_m"])
    alt = alt[alt["especie"].isin(cv.index[:8])]
    if len(alt):
        fig = px.box(alt, x="altura_m", y="especie", points=False, color_discrete_sequence=[C_VOLC],
                     category_orders={"especie": list(cv.index[:8])},
                     labels={"altura_m": "Altura del árbol caído (m)", "especie": ""},
                     title="Altura de los árboles caídos (top 8 especies, solo registros con medición)")
        mostrar(fig, showlegend=False)

with tab3:
    c1, c2 = st.columns(2)
    with c1:
        lv = v["localidad"].value_counts()
        la = a["localidad"].value_counts()
        idx = list(lv.index)
        d = pd.DataFrame({"localidad": idx, "volc": lv.reindex(idx).fillna(0).values,
                          "amen": la.reindex(idx).fillna(0).values})
        d = d[d.localidad != "Sin dato"].sort_values("volc")
        d["pv"] = d.volc / max(d.volc.sum(), 1) * 100
        d["pa"] = d.amen / max(len(a), 1) * 100
        fig = go.Figure()
        fig.add_bar(y=d.localidad, x=d.pv, orientation="h", name="% de volcamientos",
                    marker_color=C_VOLC, customdata=d.volc,
                    hovertemplate="%{y}<br>%{x:.1f}% (%{customdata:.0f} caídas)<extra></extra>")
        fig.add_bar(y=d.localidad, x=d.pa, orientation="h", name="% de árboles en amenaza",
                    marker_color=C_AMENAZA, customdata=d.amen,
                    hovertemplate="%{y}<br>%{x:.1f}% (%{customdata:.0f} árboles)<extra></extra>")
        fig.update_layout(barmode="group", title="Distribución por localidad", height=640,
                          xaxis_title="% del total de cada capa")
        mostrar(fig)
    with c2:
        e = v[v["grupo_emplazamiento"] != "Sin dato"]
        ct = pd.crosstab(e["zona_lluvia"], e["grupo_emplazamiento"], normalize="index") * 100
        ct = ct.reindex([z for z in zonas_orden if z in ct.index])
        grupos = ["Vías y andenes", "Parques y plazas", "Rondas hídricas", "Control ambiental",
                  "Zonas verdes / privadas"]
        fig = go.Figure()
        for g, col in zip(grupos, CAT_EMPL):
            if g in ct:
                fig.add_bar(x=ct.index, y=ct[g], name=g, marker_color=col,
                            marker_line=dict(color="#141414", width=2),
                            hovertemplate="%{x}<br>" + g + ": %{y:.0f}%<extra></extra>")
        fig.update_layout(barmode="stack", title="Emplazamiento de los árboles caídos por zona de lluvia",
                          yaxis_title="% de caídas en la zona", xaxis_title=f"Lluvia media anual {PER}",
                          barcornerradius=0, height=640)
        mostrar(fig)

    ea = (a.groupby("emplazamiento")
          .agg(n=("codigo_arbol", "size"),
               especies=("especie", lambda x: ", ".join(f"{k} ({c})" for k, c in x.value_counts().items())))
          .reset_index().sort_values("n"))
    if len(ea):
        fig = px.bar(ea, x="n", y="emplazamiento", orientation="h", custom_data=["especies"],
                     color_discrete_sequence=[C_AMENAZA],
                     labels={"n": "Árboles en amenaza", "emplazamiento": ""},
                     title="Árboles en amenaza por tipo de emplazamiento")
        fig.update_traces(hovertemplate="%{y}: <b>%{x}</b> árboles<br>%{customdata[0]}<extra></extra>")
        mostrar(fig, showlegend=False, height=380)

with tab4:
    st.markdown("#### Lluvia diaria")
    dias_tr = pd.DatetimeIndex(serie.attrs.get("dias_tiempo_real", ()))
    st.markdown("La fuente advierte que son **datos crudos no validados en su totalidad**. Controles aplicados:")
    desc = D["descartados"]
    cobertura = estaciones["cobertura"]
    resumen = desc.groupby(["motivo", "estacion"]).agg(lecturas=("mm", "size"), desde=("fecha", "min"),
                                                         hasta=("fecha", "max")).reset_index()
    st.markdown(
        f"- **{fmt(len(desc))} lecturas descartadas** (negativas o > {MAX_DIARIO_MM} mm en un día). "
        f"{(desc['motivo'].str.startswith('Código')).sum()} son un código de error de 5 estaciones de río "
        "(valores de ~11,5 millones de mm) entre enero y marzo de 2023; el resto de lecturas de esas "
        "estaciones cuadra con la red.\n"
        f"- **{(~estaciones['estacion_util']).sum()} estaciones excluidas** de la climatología por tener "
        f"menos del {MIN_COBERTURA:.0%} de días con dato: "
        + ", ".join(f"{e} ({c:.0%})" for e, c in cobertura[~estaciones['estacion_util']].sort_values().items())
        + ".\n"
        f"- **{len(estaciones.attrs['sin_coordenadas'])} estaciones sin coordenadas** en el catálogo: "
        f"{', '.join(estaciones.attrs['sin_coordenadas'])}.\n"
        f"- {int(estaciones['estacion_util'].sum())} estaciones válidas alimentan la interpolación "
        "(distancia inversa, 4 vecinos) y la lluvia local de cada caída (3 vecinos).\n"
        "- La capa de polígonos de precipitación 2024 se retiró del análisis: no coincidía con los "
        "pluviómetros (r = 0,00 en 53 estaciones).\n"
        + (f"- **{len(dias_tr)} días vienen de las capturas automáticas** del servicio en tiempo real "
           f"({dias_tr.min():%d/%m/%Y} – {dias_tr.max():%d/%m/%Y}), aún sin reporte mensual. Son acumulados "
           "hasta la última captura del día, por lo que pueden quedar por debajo del total; el reporte "
           "mensual los reemplaza al agregarse a Precipitacion_diaria/<año>/."
           if len(dias_tr) else ""))
    st.dataframe(resumen.assign(desde=resumen["desde"].dt.strftime("%Y-%m-%d"),
                                hasta=resumen["hasta"].dt.strftime("%Y-%m-%d")).rename(
        columns={"motivo": "Motivo", "estacion": "Estación", "lecturas": "Lecturas descartadas",
                 "desde": "Desde", "hasta": "Hasta"}), hide_index=True)

    st.markdown("#### Registro de volcamientos")
    malas = volc[~volc["fecha_confiable"]]
    lote = malas["dia"].value_counts()
    st.markdown(
        f"- **{len(malas)} registros con fecha no confiable** (el año del registro contradice la fecha). "
        f"{lote.iloc[0]} de ellos están fechados el {lote.index[0]:%d/%m/%Y} pero corresponden a eventos de "
        f"{', '.join(sorted(malas.loc[malas['dia'] == lote.index[0], 'anio'].dropna().astype(str).unique()))}: "
        "una carga en lote. Se excluyen del ciclo anual y del análisis por evento (siguen en mapas y conteos).\n"
        f"- El registro publicado termina el **{fin_ev:%d/%m/%Y}**: los volcamientos posteriores no están en "
        "el archivo, por eso el análisis evento a evento cubre solo enero‑septiembre de 2023.\n"
        f"- {(volc['altura_m'].isna()).mean():.0%} de los volcamientos no tiene altura medida (se excluyen de "
        "los análisis de altura).\n"
        f"- La fecha del registro puede ser la del reporte, no la de la caída; por eso se mira también la "
        "lluvia de los 3 días previos.")

with tab5:
    st.markdown(f"""
*Cifras con los datos completos, sin filtros.*

**1. Evento a evento, las caídas siguen a la lluvia: con aguaceros, el número de caídas se multiplica.**
Entre enero y septiembre de 2023 (448 caídas con fecha confiable), el 9 % de las caídas ocurrió un día con ≥ 20 mm en
su sitio, cuando solo el 3 % de los días llovió así (2,8 veces lo esperable); el 35 % tuvo ≥ 20 mm en los 3 días previos,
frente al 15 % de los días (2,4 veces). A escala de ciudad, tras 3 días con más de 25 mm caen en promedio 5,1 árboles
por día, frente a 1,3 tras 3 días secos: unas 4 veces más. Es la primera evidencia directa, no estacional, de la relación.
Límite: un solo año parcial; la fecha registrada puede ser la del reporte.

**2. La saturación acumulada pesa: el ciclo anual de caídas sigue a la lluvia de dos meses.**
Las caídas 2011‑2023 tienen el mismo ciclo bimodal que la lluvia {PER} (picos en abril y noviembre). La correlación
mensual con la lluvia del mismo mes es r = 0,78 y sube a **r = 0,91** con la del mes más el anterior; dentro de 2023, mes a
mes, r = 0,85 (enero‑agosto). Por eso mayo y junio siguen con muchas caídas aunque la lluvia baja, y octubre, muy lluvioso,
tiene pocas: el pico llega en noviembre. En los datos por evento, ≥ 150 mm en 30 días duplica la frecuencia esperada (2,2×).

**3. Donde más llueve, más árboles se caen: 3,1 veces más caídas por km² en el tercio más lluvioso.**
Con la superficie interpolada de 63 pluviómetros, el tercio más lluvioso del área urbana (≥ 1.070 mm/año, nororiente y
cerros) concentra el 48 % de los volcamientos (19,7 por km²) frente al 16 % del tercio más seco (6,3 por km²). El 48 % de
los árboles en amenaza está en esa zona. Límite: es también la zona con más árboles y más reportes (Suba, Usaquén,
Chapinero); sin censo de arbolado no se separa del todo lluvia y densidad. Los hallazgos 1 y 2, que comparan en el
tiempo el mismo sitio o la misma ciudad, no tienen ese problema.

**4. Las acacias dominan ambas listas y el eucalipto concentra la consecuencia.**
Acacia japonesa es el 55 % del inventario en amenaza (17 de 31) y la 2.ª especie con más caídas (600); con las demás
acacias suman 1.974 caídas (37 %). El eucalipto común cae menos (249), pero sus ejemplares en amenaza promedian 19 m
(hasta 31 m). Especies con muchas caídas y ausentes del inventario (acacia negra, acacia morada, sauco, caucho sabanero)
son un **vacío de vigilancia**. *Hipótesis a seguir:* en 2023, el 60 % de las caídas de ciprés vino tras ≥ 20 mm en 3 días
(frente a ~35 % del total), lo que sugiere una especie especialmente sensible a la lluvia; pero son solo 25 casos.

**Lo que no se sostuvo.** Con la capa de polígonos 2024 (ya retirada) parecía que la lluvia no explicaba la distribución
y que los andenes ganaban peso en zonas húmedas; con los pluviómetros, lo primero se invierte y lo segundo desaparece
(37‑40 % de caídas en vías y andenes en las tres zonas).

**Condición actual.** La lluvia de los últimos {VENTANA_ANTECEDENTE} días ({ini_60d:%d/%m} – {fin_serie:%d/%m/%Y}) en
los sitios de los árboles en amenaza está entre 53 % y 85 % de lo normal para esas fechas (2023‑2025): la segunda
temporada de 2026 viene más seca, lo que según el hallazgo 2 reduce la saturación del suelo.

**Calidad de datos.** El árbol 15010202000789 sigue "en amenaza" pero cayó el 20/07/2023 *sin concepto técnico
previo*; 29 de 31 registros del inventario no se actualizan desde 2005‑2007. Ver la pestaña Calidad de datos.

**Siguiente paso:** con los volcamientos de septiembre de 2023 en adelante, el análisis evento a evento pasaría de 8 meses
a más de 3 años y permitiría fijar umbrales de alerta (p. ej., mm en 3 días) con respaldo estadístico.
""")

# ---------------------------------------------------------------- tabla operativa
st.subheader("Listado priorizado para cuadrillas de campo")
st.caption(
    f"Índice de prioridad (0‑100) = 30 % altura + 25 % lluvia media anual del sitio (pluviómetros {PER}) "
    f"+ 25 % caídas históricas de la especie + 20 % caídas registradas a menos de {RADIO_VECINDAD_M} m. "
    "Alta ≥ 60 · Media 40‑60 · Baja < 40. Los filtros de la barra lateral aplican aquí.")

orden_hoy = st.checkbox(f"Subir al inicio los árboles con lluvia fuerte hoy (≥ {umbral_hoy} mm)",
                        value=True)
a_t = a.assign(alerta_hoy=a["lluvia_hoy_mm"] >= umbral_hoy)
if orden_hoy:
    a_t = a_t.sort_values(["alerta_hoy", "indice_prioridad"], ascending=False)
tabla = a_t.assign(
    alerta_hoy=a_t["alerta_hoy"].map({True: "Lluvia fuerte hoy", False: ""}),
    fecha_actualizacion=a_t["fecha_actualizacion"].dt.strftime("%Y-%m-%d"),
    fecha_volcamiento_registrado=a_t["fecha_volcamiento_registrado"].dt.strftime("%Y-%m-%d"),
    altura_m=a_t["altura_m"].round(1),
    latitud=a_t.geometry.y.round(6), longitud=a_t.geometry.x.round(6),
)
tabla.insert(0, "rango", range(1, len(tabla) + 1))
cols = {"rango": "Rango", "indice_prioridad": "Índice", "nivel_prioridad": "Prioridad",
        "alerta_hoy": "Alerta hoy",
        "codigo_arbol": "Código árbol", "especie": "Especie", "altura_m": "Altura (m)",
        "localidad": "Localidad", "upz": "UPZ", "emplazamiento": "Emplazamiento",
        "lluvia_anual_mm": "Lluvia media anual (mm)", "zona_lluvia": "Zona de lluvia",
        "dias_fuertes_anio": f"Días ≥ {UMBRAL_DIA_FUERTE} mm/año",
        "lluvia_60d_mm": f"Lluvia últimos {VENTANA_ANTECEDENTE} días (mm)",
        "pct_normal_60d": f"% de lo normal ({VENTANA_ANTECEDENTE} días)",
        "lluvia_hoy_mm": f"Lluvia hoy (mm, {ultima_lectura:%d/%m %H:%M})",
        "pluviometro_cercano": "Pluviómetro cercano", "dist_pluviometro_km": "Dist. pluviómetro (km)",
        "caidas_especie": "Caídas de la especie", "caidas_100m": f"Caídas a <{RADIO_VECINDAD_M} m",
        "fecha_actualizacion": "Última actualización", "alerta": "Alerta",
        "fecha_volcamiento_registrado": "Fecha volcamiento registrado",
        "latitud": "Latitud", "longitud": "Longitud"}
tabla = pd.DataFrame(tabla[list(cols)]).rename(columns=cols)

st.dataframe(
    tabla, hide_index=True, width="stretch",
    column_config={"Índice": st.column_config.ProgressColumn("Índice", min_value=0, max_value=100,
                                                             format="%.0f")},
)
st.download_button(
    "⬇️ Descargar listado priorizado (CSV)",
    tabla.to_csv(index=False).encode("utf-8-sig"),
    file_name="arboles_priorizados_cuadrillas.csv", mime="text/csv", type="primary",
    disabled=tabla.empty,
)
