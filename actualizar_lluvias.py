"""Actualiza el histórico de lluvia diaria con el servicio en tiempo real del SAB (IDIGER).

Consulta ServletTipoSensores (pluviómetros), toma el acumulado del día (ACUMULADODIA) de cada
estación con la fecha de su última lectura (FECHALECTURA, hora local de Bogotá) y lo integra en
Precipitacion_diaria/lluvia_diaria_sab.csv:

- Una fila por (fecha, estación). Si el script corre varias veces el mismo día, se conserva el
  MAYOR acumulado (el acumulado solo crece durante el día y se reinicia a medianoche).
- Los valores físicamente imposibles (< 0 o > 150 mm) solo se conservan si no hay otro dato del
  mismo día; así un código de error del sensor no tapa una lectura válida.
- Las estaciones que no transmiten hoy repiten su última lectura: quedan registradas en la fecha
  de esa lectura, no en la de hoy.

También guarda la respuesta cruda en ServletTipoSensores.json (la usa el tablero para la
condición del día y como catálogo de coordenadas).

Solo depende de requests y pandas, para correr en GitHub Actions sin el resto del proyecto.

Uso:
    python actualizar_lluvias.py                       # consulta el servicio
    python actualizar_lluvias.py --archivo foto.json   # integra una respuesta guardada
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import requests

URL = os.environ.get("SAB_URL", "https://app.sab.gov.co//sab/ServletTipoSensores?idtiposensor=5")
BASE = Path(__file__).parent
HISTORICO = BASE / "Precipitacion_diaria" / "lluvia_diaria_sab.csv"
FOTO = BASE / "ServletTipoSensores.json"
MAX_DIARIO_MM = 150  # mismo criterio que pluviometria.py
COLUMNAS = ["fecha", "idestacion", "estacion", "localidad", "latitud", "longitud",
            "acumulado_mm", "fecha_lectura", "capturado_utc"]


def descargar(url: str, intentos: int = 3) -> dict:
    ultimo_error = None
    for i in range(intentos):
        try:
            r = requests.get(url, timeout=30, headers={"User-Agent": "actualizar-lluvias/1.0"})
            r.raise_for_status()
            datos = r.json()
            if not isinstance(datos, dict) or not isinstance(datos.get("TipoSensores"), list):
                raise ValueError("la respuesta no trae la clave 'TipoSensores'")
            if not datos["TipoSensores"]:
                raise ValueError("'TipoSensores' viene vacío")
            return datos
        except (requests.RequestException, ValueError) as e:
            ultimo_error = e
            print(f"Intento {i + 1}/{intentos} falló: {e}", file=sys.stderr)
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"No se pudo consultar el servicio: {ultimo_error}")


def a_registros(datos: dict, capturado: str) -> pd.DataFrame:
    d = pd.DataFrame(datos["TipoSensores"])
    faltan = {"IDESTACION", "ESTACION", "ACUMULADODIA", "FECHALECTURA"} - set(d.columns)
    if faltan:
        raise ValueError(f"Faltan campos en la respuesta: {sorted(faltan)}")
    if "TIPOSENSOR" in d:
        d = d[d["TIPOSENSOR"].astype(str).str.lower().str.startswith("pluvio")]
    lectura = pd.to_datetime(d["FECHALECTURA"].astype(str).str[:19], errors="coerce")
    out = pd.DataFrame({
        "fecha": lectura.dt.strftime("%Y-%m-%d"),
        "idestacion": pd.to_numeric(d["IDESTACION"], errors="coerce").astype("Int64"),
        "estacion": d["ESTACION"].astype(str).str.strip(),
        "localidad": d.get("LOCALIDAD", pd.Series(index=d.index, dtype=str)),
        "latitud": pd.to_numeric(d.get("LATITUD"), errors="coerce"),
        "longitud": pd.to_numeric(d.get("LONGITUD"), errors="coerce"),
        "acumulado_mm": pd.to_numeric(d["ACUMULADODIA"], errors="coerce"),
        "fecha_lectura": lectura.dt.strftime("%Y-%m-%d %H:%M:%S"),
        "capturado_utc": capturado,
    })
    return out.dropna(subset=["fecha", "idestacion", "acumulado_mm"])[COLUMNAS]


def integrar(historico: pd.DataFrame, nuevos: pd.DataFrame) -> pd.DataFrame:
    partes = [d for d in (historico, nuevos) if len(d)]
    todo = pd.concat(partes, ignore_index=True) if partes else nuevos.copy()
    todo["_valido"] = todo["acumulado_mm"].between(0, MAX_DIARIO_MM)
    # Por (fecha, estación): primero los valores válidos, luego el mayor acumulado, luego el más reciente
    todo = todo.sort_values(["_valido", "acumulado_mm", "fecha_lectura"], ascending=False)
    todo = todo.drop_duplicates(["fecha", "idestacion"], keep="first").drop(columns="_valido")
    return todo.sort_values(["fecha", "idestacion"]).reset_index(drop=True)


def leer_historico() -> pd.DataFrame:
    if not HISTORICO.exists():
        return pd.DataFrame(columns=COLUMNAS)
    h = pd.read_csv(HISTORICO, dtype={"fecha": str, "fecha_lectura": str, "capturado_utc": str})
    h["idestacion"] = h["idestacion"].astype("Int64")
    return h[COLUMNAS]


def guardar(df: pd.DataFrame, ruta: Path, **kw) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    tmp = ruta.with_suffix(ruta.suffix + ".tmp")
    df.to_csv(tmp, index=False, **kw)
    tmp.replace(ruta)  # escritura atómica: nunca queda un CSV a medio escribir


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--archivo", type=Path, help="Integrar una respuesta JSON guardada en vez de consultar")
    args = p.parse_args()

    capturado = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    try:
        if args.archivo:
            datos = json.loads(args.archivo.read_text(encoding="utf-8"))
        else:
            datos = descargar(URL)
        nuevos = a_registros(datos, capturado)
    except Exception as e:  # sin datos nuevos no se toca nada en disco
        print(f"ERROR: {e}", file=sys.stderr)
        return 1

    historico = leer_historico()
    antes = len(historico)
    combinado = integrar(historico, nuevos)
    guardar(combinado, HISTORICO)
    if not args.archivo:
        tmp = FOTO.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(datos, ensure_ascii=False), encoding="utf-8")
        tmp.replace(FOTO)

    hoy = nuevos["fecha"].max()
    de_hoy = nuevos[nuevos["fecha"] == hoy]
    print(f"Estaciones leídas: {len(nuevos)} ({len(de_hoy)} con lectura del {hoy}).")
    print(f"Histórico: {antes} → {len(combinado)} filas "
          f"({combinado['fecha'].min()} a {combinado['fecha'].max()}).")
    if len(de_hoy):
        top = de_hoy.loc[de_hoy["acumulado_mm"].idxmax()]
        print(f"Máximo del {hoy}: {top.acumulado_mm} mm en {top.estacion}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
