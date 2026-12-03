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

## Actualización automática de la lluvia (GitHub Actions)

`.github/workflows/actualizar_datos.yml` corre cada 8 horas, a las 23:50, 07:50 y 15:50 de Bogotá (y a mano desde la pestaña *Actions*). La corrida de las 23:50 deja el acumulado del día casi completo:

1. `actualizar_lluvias.py` consulta el servicio en tiempo real del SAB (IDIGER), toma el acumulado del día (`ACUMULADODIA`) de cada pluviómetro y lo integra en `Precipitacion_diaria/lluvia_diaria_sab.csv` (una fila por fecha y estación; si corre varias veces el mismo día se queda con el mayor acumulado válido). También guarda la respuesta cruda en `ServletTipoSensores.json`.
2. Hace commit y push de esos dos archivos; Streamlit Cloud toma el cambio y el tablero invalida su caché al detectar archivos nuevos.

Los reportes mensuales `.xls` tienen prioridad sobre las capturas: al agregar el reporte de un mes, sus días reemplazan a los capturados. Si el servicio falla, el script termina con error y no modifica ningún archivo.

Requisito en GitHub: *Settings → Actions → General → Workflow permissions* debe permitir escritura ("Read and write permissions"), o al menos no restringir el `permissions: contents: write` del flujo.
