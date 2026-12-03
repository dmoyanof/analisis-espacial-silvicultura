# Riesgo de volcamiento del arbolado urbano · Bogotá

Tablero Streamlit que cruza el inventario de árboles en amenaza de volcamiento y el registro histórico de volcamientos (2011 – sep. 2023) (Datos Abiertos Bogotá, SDA / JBB) con la red de pluviómetros de Bogotá (lluvia diaria 2023‑2026 y lectura del día).

```bash
pip install -r requirements.txt
streamlit run app.py
```

- `procesamiento.py`: limpieza, traducción de códigos (localidad, emplazamiento), marca de fechas no confiables en volcamientos, contorno urbano aproximado e índice de prioridad.
- `pluviometria.py`: lectura de `Precipitacion_diaria/<año>/*.xls`, control de calidad (descarta valores < 0 o > 150 mm/día y estaciones con < 75 % de días con dato), climatología por estación, interpolación IDW y análisis evento a evento (lluvia local antes de cada caída vs. días de control).
- `app.py`: el tablero (KPIs, mapa multicapa, correlaciones, listado descargable).
- `ServletTipoSensores.json`: foto de la red de pluviómetros (acumulado del día). Si se define `PLUVIOMETROS_URL` (variable de entorno o *secret* de Streamlit) con la URL del servicio, el tablero la consulta cada 10 min y usa el archivo local como respaldo.
- `.streamlit/config.toml`: tema oscuro fijo.

Para Streamlit Cloud: subir la carpeta completa (incluidos los dos `.geojson`, `ServletTipoSensores.json` y la carpeta `Precipitacion_diaria`) a un repositorio y apuntar a `app.py`.
