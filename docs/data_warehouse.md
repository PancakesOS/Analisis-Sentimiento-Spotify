# Almacén de datos por capas: bronze, silver y gold

Este documento describe el almacén del proyecto (Tarea 7):

- qué hay en cada capa y en qué esquema;
- cómo se carga de forma incremental, con su punto de control;
- la transformación, en archivos versionados, uno por tabla, que corren en el orden de sus dependencias;
- las pruebas que buscan filas malas y qué hace el flujo cuando algo falla;
- el registro de corridas;
- la prueba de que correr la carga dos veces deja gold igual.

Complementa la sección 7 c del RFC ([rfc.md](rfc.md)) y el README.

## 1. Las capas, cada una en su esquema

```text
Fuentes           Zona de aterrizaje (archivos)      bronze (tal como llegó)     silver (limpio)              gold (negocio)
───────────────   ─────────────────────────────      ───────────────────────     ────────────────────────     ──────────────────────
CSV del chart  ─▶ data/landing/charts/*.csv     ─▶   bronze.chart_record    ─▶   dim_artist, dim_song,   ─▶   song_week_reaction
LRCLIB         ─▶ raw/lyrics/<uri>.json         ─▶   bronze.lyrics_response ─▶   song_uri, song_artist,       v_p1 … v_p7
search.list    ─▶ raw/search/<uri>.json         ─▶   bronze.youtube_search       fact_chart_week,             v_business_check
videos.list    ─▶ raw/stats/<día>/<hora>.json   ─▶   bronze.youtube_stats   ─▶   fact_video_daily,            model_run,
Kafka          ─▶ raw/comments/<día>.log        ─▶   bronze.youtube_comment ─▶   fact_comment                 model_prediction
```

| Capa | Esquema | Qué contiene | Quién escribe | Retención |
|---|---|---|---|---|
| **Bronze** | `bronze` | Cada registro tal como llegó de la fuente, sin limpiar ni convertir: el CSV del chart como texto, las respuestas de las APIs como jsonb y cada mensaje de Kafka como texto. Solo se agregan filas. | `warehouse/bronze/` | `youtube_comment`: 29 días (política de YouTube). Lo demás se conserva. |
| **Silver** | `silver` | El modelo dimensional a grano atómico: dimensiones, tabla puente y hechos, validados, normalizados, deduplicados y con el sentimiento ya calculado. | `warehouse/silver/` | `fact_comment`: 29 días. Lo demás se conserva. |
| **Gold** | `gold` | Lo que consume el negocio: la reacción por canción y semana, una vista por pregunta de Laura, el criterio de negocio y el modelo. El dashboard solo lee de aquí. | `warehouse/gold/` | Se conserva: es lo único que queda de los comentarios después de 30 días. |
| Control | `control` | No son datos del negocio: archivos cargados, cuota, marcas de agua, puntos de control, registro de corridas, filas rechazadas y validación manual. | Todos | Se conserva |

**La zona de aterrizaje** son los archivos que dejan las fuentes antes de bronze. La descarga del chart es manual, porque los términos de Spotify prohíben automatizarla; los trabajos de ingesta (`lyrics_fetcher`, `video_finder`, `stats_snapshot`, `comments_producer` + `consumer`) llaman a las APIs y solo escriben archivos. Así:

- bronze se puede volver a llenar sin gastar cuota de YouTube;
- `verify.py` concilia la base contra el archivo original.

**Por qué el modelo estrella está en silver y no en gold.** Las tablas de hechos guardan un renglón por evento (un comentario, una canción en una semana, un video en un día): es el dato atómico ya limpio, del que sale cualquier agregado. Gold son los productos terminados que responden una pregunta concreta.

**Cómo se nombran.** La base busca las tablas en `silver, gold, control` (`search_path`), así que el código las nombra sin esquema; las de bronze siempre se escriben con el suyo (`bronze.youtube_comment`). Para verlas:

```sql
\dn+                   -- los esquemas, con su descripción
\dt bronze.*           -- las tablas de bronze
\dt silver.*           -- las de silver
\dv gold.*             -- las vistas de gold
```

`verify.py` (revisión 12) comprueba que cada tabla y vista esté en su capa y que no quede nada suelto en `public`.

## 2. Carga incremental: cada corrida lee solo lo nuevo

Cada paso guarda su **punto de control** y en la siguiente corrida solo lee lo que está después de él. El punto de control se escribe en la misma transacción que los datos: si el paso falla, ni los datos ni el punto se mueven, y la siguiente corrida repite lo que faltó.

| Paso | Lee | Punto de control | Dónde se guarda |
|---|---|---|---|
| `bronze.chart_record` | CSV de `data/landing/charts/` | sha256 de cada archivo | las filas de `bronze.chart_record` |
| `bronze.youtube_comment` | `raw/comments/<día>.log` | byte hasta el que se leyó cada archivo | `control.etl_checkpoint` |
| `bronze.lyrics_response`, `bronze.youtube_search` | `raw/lyrics/`, `raw/search/` | fecha de modificación de cada archivo | `control.etl_checkpoint` |
| `bronze.youtube_stats` | `raw/stats/<día>/<hora>.json` | ruta del archivo (llave única) | las filas de `bronze.youtube_stats` |
| Grupo del chart (silver) | `bronze.chart_record` | sha256 de los archivos ya cargados o rechazados | `control.etl_loaded_file` |
| `silver.fact_comment` | `bronze.youtube_comment` | último id procesado | `control.etl_checkpoint` |
| `silver.fact_video_daily` | `bronze.youtube_stats` | último id procesado | `control.etl_checkpoint` |
| `silver.dim_song_lyrics` | `bronze.lyrics_response` | `model_version` de cada canción | `silver.dim_song` |
| `gold.song_week_reaction` | `silver.fact_comment` | `last_ingested_at` de cada pareja canción–semana | `gold.song_week_reaction` |
| `gold.model_run` | `gold.v_model_dataset` | huella md5 de los datos | `gold.model_run` |

```sql
SELECT step, value, updated_at FROM control.etl_checkpoint ORDER BY step;
```

## 3. Transformación: un archivo por tabla, en el orden de sus dependencias

Cada tabla (o vista) tiene su propio archivo en `warehouse/`, versionado en git. El archivo dice qué tabla escribe y de cuáles depende:

- **Python** (cuando hace falta lógica que no cabe en SQL: validar el CSV, la identidad de las canciones, el modelo de sentimiento):

    ```python
    TARGET = "silver.fact_comment"
    DEPENDS_ON = ["bronze.youtube_comment", "silver.dim_song", "silver.dim_song (letra)",
                  "silver.fact_chart_week"]
    def run(ctx) -> Result: ...
    ```

- **SQL** (todo lo demás):

    ```sql
    -- destino: gold.v_p1
    -- depende_de: silver.fact_chart_week, gold.song_week_reaction, gold.emotion_es, gold.v_chart_week, gold.v_song
    -- tipo: vista
    CREATE VIEW gold.v_p1 AS ...
    ```

El orquestador (`warehouse/run.py`) lee esos encabezados y calcula el orden: primero bronze, luego silver y luego gold. Dentro de cada capa usa un orden topológico: un paso corre después de todos los que escriben las tablas de las que depende. Los empates se rompen por nombre, así que el orden es siempre el mismo, y un ciclo es un error. Para ver el orden:

```bash
docker compose exec batch /app/.venv/bin/python -m warehouse.run --plan
```

| # | Paso (archivo) | Destino | Depende de |
|---|---|---|---|
| 1 | `bronze/chart_record.py` | `bronze.chart_record` | CSV de la zona de aterrizaje |
| 2 | `bronze/lyrics_response.py` | `bronze.lyrics_response` | `raw/lyrics/` |
| 3 | `bronze/youtube_comment.py` | `bronze.youtube_comment` | `raw/comments/` |
| 4 | `bronze/youtube_search.py` | `bronze.youtube_search` | `raw/search/` |
| 5 | `bronze/youtube_stats.py` | `bronze.youtube_stats` | `raw/stats/` |
| 6 | `silver/dim_artist.py` | `silver.dim_artist` | `bronze.chart_record` |
| 7 | `silver/dim_song.py` | `silver.dim_song` | `bronze.chart_record`, `silver.dim_artist` |
| 8 | `silver/song_artist.py` | `silver.song_artist` | `silver.dim_song`, `silver.dim_artist` |
| 9 | `silver/song_uri.py` | `silver.song_uri` | `silver.dim_song` |
| 10 | `silver/fact_chart_week.py` | `silver.fact_chart_week` | `silver.dim_song`, `silver.song_uri`, `silver.song_artist` |
| 11 | `silver/dim_song_lyrics.py` | `silver.dim_song (letra)` | `bronze.lyrics_response`, `silver.dim_song` |
| 12 | `silver/fact_video_daily.sql` | `silver.fact_video_daily` | `bronze.youtube_stats`, `silver.dim_song` |
| 13 | `silver/fact_comment.py` | `silver.fact_comment` | `bronze.youtube_comment`, `silver.dim_song`, `silver.dim_song (letra)`, `silver.fact_chart_week` |
| 14 | `gold/emotion_es.sql` | `gold.emotion_es` (función) | — |
| 15 | `gold/song_week_reaction.sql` | `gold.song_week_reaction` | `silver.fact_comment`, `silver.dim_date` |
| 16–26 | `gold/v_chart_week.sql`, `v_label`, `v_video_week`, `v_song`, `v_model_dataset`, `v_p1`, `v_p3`, `v_p4`, `v_p6`, `v_p7`, `v_song_longevity` | una vista cada uno | silver y las vistas anteriores |
| 27 | `gold/model_run.py` | `gold.model_run` | `gold.v_model_dataset` |
| 28–30 | `gold/v_business_check.sql`, `v_p2`, `v_p5` | una vista cada uno | vistas anteriores |
| 31 | `gold/model_prediction.py` | `gold.model_prediction` | `gold.model_run`, `gold.v_model_dataset` |

Dos detalles:

- **Los 5 pasos del chart (6 a 10) corren juntos, por archivo, en una sola transacción.** Cada uno escribe su tabla, pero la identidad de una canción (a qué `song_key` pertenece una URI) se decide entre ellos. Si el archivo se cargara a medias, quedarían canciones sin semana o semanas sin canciones. Por eso el orquestador abre una transacción por CSV pendiente y corre los 5 en orden dentro de ella: o queda el archivo completo, o nada. `silver/chart_file.py` tiene lo que comparten: la validación del CSV y qué archivos están pendientes.
- **`dim_song` tiene dos pasos.** `dim_song.py` crea la canción y su título, artista y sello; `dim_song_lyrics.py` agrega el sentimiento de la letra (destino `silver.dim_song (letra)`). Así cada paso escribe sus propias columnas, y quien necesita el idioma de la letra (`fact_comment`) depende explícitamente del segundo.

Las vistas se crean con `CREATE OR REPLACE VIEW`. Si cambiaron sus columnas, el orquestador la borra y la vuelve a crear; las que dependen de ella se recrean después, porque van más adelante en el orden.

## 4. Diccionario de datos

### Bronze

| Tabla | Grano | Llave | Columnas |
|---|---|---|---|
| `chart_record` | Un renglón de un CSV del chart | (`file_sha256`, `record_number`) | `file_sha256`, `file_name`, `record_number` (0 = encabezado), `fields` (los valores como texto; NULL si el archivo no se pudo leer), `note`, `landing_path`, `loaded_at` |
| `youtube_comment` | Una línea del crudo de Kafka | `id`; única por (`landing_file`, `byte_end`) | `id`, `landing_file`, `byte_end`, `raw_line`, `loaded_at` |
| `lyrics_response` | Una respuesta de LRCLIB para una canción | (`spotify_uri`, `payload_sha256`) | `spotify_uri`, `payload_sha256`, `payload` (jsonb), `landing_path`, `loaded_at` |
| `youtube_search` | Una respuesta de `search.list` | (`spotify_uri`, `payload_sha256`) | igual que `lyrics_response` |
| `youtube_stats` | Una foto de estadísticas | `id`; única por `landing_path` | `id`, `landing_path`, `captured_at`, `payload` (jsonb), `loaded_at` |

### Silver

| Tabla | Grano | Llave | Columnas |
|---|---|---|---|
| `dim_date` | Un día, de 2005 a 2035 | `date_key` (AAAAMMDD) | `date_key`, `date`, `chart_week_end` (jueves de su semana del chart), `month`, `year` |
| `dim_artist` | Un artista | `artist_key`; única por `artist_name_norm` | `artist_key`, `artist_name`, `artist_name_norm`, `updated_at` |
| `dim_song` | Una canción | `song_key` (sustituta); natural: la URI de Spotify | `song_key`, `spotify_uri`, `track_name`, `track_name_norm`, `main_artist_key`, `label`, `label_norm`, `youtube_video_id`, `video_match`, `video_checked_at`, `lyrics_status`, `lyrics_checked_at`, `lrclib_id`, `lyrics_language`, `lyrics_sentiment`, `lyrics_p_pos`, `lyrics_p_neu`, `lyrics_p_neg`, `lyrics_emotion`, `model_version`, `first_seen_week`, `updated_at` |
| `song_uri` | Una URI de Spotify | `spotify_uri` | `spotify_uri`, `song_key`, `link_reason` (original, previous_rank o reentry), `linked_at` |
| `song_artist` (puente) | Un artista en una canción | (`song_key`, `artist_key`) | `song_key`, `artist_key`, `artist_order` (1 = principal) |
| `fact_chart_week` | Una canción en una semana del chart | (`week_key`, `song_key`) | `week_key`, `song_key`, `rank`, `peak_rank`, `previous_rank`, `weeks_on_chart`, `streams` |
| `fact_comment` | Un comentario principal | `comment_id` | `comment_id`, `song_key`, `video_id`, `date_key`, `published_at`, `ingested_at`, `text_original`, `like_count`, `reply_count`, `p_pos`, `p_neu`, `p_neg`, `score` (calculada), `sentiment`, `emotion`, `model_version`, `discarded` |
| `fact_video_daily` | Un video en un día (*snapshot* periódico) | (`date_key`, `song_key`) | `date_key`, `song_key`, `video_id`, `view_count`, `like_count`, `comment_count` (acumulados), `captured_at` |

### Gold

| Objeto | Qué es | Sale de |
|---|---|---|
| `song_week_reaction` (tabla) | Reacción por canción y semana: `n_comments`, `pct_pos`, `pct_neu`, `pct_neg`, `avg_score`, `dominant_emotion`, `last_ingested_at` | `fact_comment` (no descartados) |
| `model_run` (tabla) | Un entrenamiento: huella, semanas, métricas contra el baseline y coeficientes | `v_model_dataset` |
| `model_prediction` (tabla) | Probabilidad de subir de cada canción del top 50 más reciente | `v_model_dataset` y el modelo |
| `v_chart_week`, `v_label`, `v_song`, `v_video_week`, `v_song_longevity`, `v_model_dataset` | Vistas de apoyo | silver |
| `v_p1` … `v_p7` | Una vista por pregunta de negocio (RFC, sección 7 b) | silver y las vistas de apoyo |
| `v_business_check` | Criterio de negocio: cuántas candidatas del resumen suben la semana siguiente | `v_p1`, `v_model_dataset` |

### Control

| Tabla | Para qué |
|---|---|
| `etl_run` | Registro de corridas: un renglón por paso y corrida (ver la sección 7) |
| `etl_checkpoint` | Punto de control de cada paso incremental |
| `rejected_row` | Filas mal formadas que un paso no pudo cargar: referencia a bronze y motivo, nunca el contenido |
| `etl_loaded_file` | Cada CSV del chart: sha256, semana, filas, `status` (`loaded`, `replaced` o `rejected`) y motivo |
| `etl_quota_usage` | Unidades de cuota de YouTube por día y método |
| `video_watermark` | Por video: el comentario más reciente leído, la carga histórica y si tiene los comentarios desactivados |
| `sentiment_label`, `video_check` | Validación manual de los criterios de éxito |

## 5. Pruebas que buscan filas malas

Hay dos niveles:

**a) Validación al cargar (fila por fila).** Silver rechaza lo que viene mal de bronze, con su motivo:

| Dónde | Qué rechaza | Qué hace | Por qué |
|---|---|---|---|
| CSV del chart | Nombre sin fecha en jueves, encabezado distinto, tipos o rangos inválidos, `rank` o `uri` repetidos, más de 5 lugares faltantes | Rechaza **el archivo completo**: queda `rejected` en `control.etl_loaded_file` con el motivo, y sus filas cuentan como rechazadas | Un chart a medias daría lugares y streams incompletos; es mejor quedarse con la semana anterior y descargar el archivo otra vez |
| Comentarios | JSON inválido, campos faltantes o de otro tipo, texto vacío | Rechaza **esa línea**: queda en `control.rejected_row` (id de bronze y motivo) y el resto sigue | Una línea mala no debe detener las demás |
| Comentarios | Duplicados, video que ya no es de ninguna canción, canción con letra en inglés | No los carga y los cuenta por motivo en `etl_run.detail` | Son reglas del diseño, no errores |

**b) Pruebas de datos (`warehouse/data_tests/`, una consulta por archivo).** Corren después de silver y después de gold. Cada una regresa las filas malas que encuentra, y su encabezado dice qué busca, su severidad, qué hace el flujo si falla y por qué:

| # | Prueba | Tabla | Busca | Severidad | Si falla | Por qué |
|---|---|---|---|---|---|---|
| 1 | `chart_rank_valido` | `fact_chart_week` | `rank` fuera de 1–200 o repetido en una semana | **bloquea** | gold no se actualiza en esta corrida | El rank es la base de P1, P2, P6 y el modelo; un rank repetido solo sale de una carga corrupta |
| 2 | `chart_semana_completa` | `fact_chart_week` | Semanas con menos de 195 o más de 200 canciones | **bloquea** | gold no se actualiza | Una semana a medias daría porcentajes de streams y un índice de ánimo falsos |
| 3 | `comment_probabilidades` | `fact_comment` | Probabilidades que no suman 1, o `sentiment` que no es la clase con mayor probabilidad | **bloquea** | gold no se actualiza | El modelo o la carga se rompieron; la reacción saldría con porcentajes falsos |
| 4 | `comment_retencion` | `fact_comment`, `bronze.youtube_comment` | Texto de comentarios de más de 30 días | **bloquea** | gold no se actualiza; hay que correr `transform.retention` | Regla legal de YouTube: se detiene todo hasta cumplirla |
| 5 | `comment_sin_autor` | `bronze.youtube_comment` | Mensajes con campos del autor | **bloquea** | gold no se actualiza; hay que corregir el producer y borrar esas filas | El diseño nunca guarda ni publica datos del autor |
| 6 | `comment_descarte_pendiente` | `fact_comment` | Comentarios que cuentan aunque su video ya no es el de su canción o la letra está en inglés | **bloquea** | gold no se actualiza | La reacción mezclaría comentarios de otro video |
| 7 | `comment_fecha_futura` | `fact_comment` | Comentarios publicados más de una hora después de guardarse | avisa | se anota; gold sí se actualiza | Un reloj o dato raro; son pocos y solo afectan su semana |
| 8 | `song_artista_principal` | `dim_song`, `song_artist` | Canciones cuyo artista de orden 1 no es su artista principal | avisa | se anota | Afecta a quién se atribuye la canción, no a los números |
| 9 | `video_vistas_bajan` | `fact_video_daily` | Vistas acumuladas que bajan de un día a otro | avisa | se anota | YouTube a veces quita vistas falsas; la foto es correcta, pero P6 sale más baja |
| 10 | `reaccion_proporciones` | `song_week_reaction` | Proporciones que no suman 1, o parejas sin comentarios | **bloquea** | la corrida queda como fallo y se marca el error | Es la tabla que lee el dashboard |

«Gold no se actualiza» significa que el orquestador **omite todos los pasos de gold** en esa corrida (quedan registrados como `omitido`): el dashboard sigue mostrando la última versión buena en lugar de una construida sobre datos malos, y la corrida queda con estado `fallo`. En la siguiente corrida, si el problema ya se corrigió, gold se pone al día solo.

## 6. Qué hace el flujo cuando algo falla

| Falla | Qué hace | Por qué |
|---|---|---|
| Un paso lanza un error | ROLLBACK de su transacción (datos y punto de control quedan como estaban), se registra con estado `error` y la corrida sigue con los pasos que no dependen de él | La siguiente corrida repite lo que faltó sin duplicar nada |
| Un paso depende de uno que falló | Se registra como `omitido`, sin correr | No tiene caso calcularlo con datos incompletos |
| Un CSV del chart no pasa la validación | Se rechaza completo y no se vuelve a intentar (su sha256 queda registrado) | Un archivo nuevo, bien descargado, tiene otro sha256 y se carga solo |
| Una prueba que bloquea encuentra filas malas | Se omiten todos los pasos de gold; la corrida queda como `fallo` | El dashboard no debe mostrar números construidos sobre datos malos |
| Una prueba que avisa encuentra filas | Se anota en el log y en `etl_run`; todo sigue | El problema es acotado y detener todo sería peor |
| Se pierde la conexión con PostgreSQL | La corrida se detiene; la siguiente vuelve a empezar | Cada paso guarda su avance solo después del COMMIT |
| Cron lanza una corrida mientras otra sigue | La segunda se omite (candado `flock`) | Dos corridas a la vez podrían repetir trabajo |

El manual de operación ([operacion.md](operacion.md)) dice qué hacer a mano en cada caso.

## 7. Registro de corridas

Cada paso de cada corrida deja un renglón en `control.etl_run`:

| Columna | Qué es |
|---|---|
| `run_id` | La corrida del orquestador (los trabajos de ingesta usan la suya) |
| `step` | El paso: `silver.fact_comment`, `prueba.chart_rank_valido`, `ingesta.video_finder`… |
| `layer` | `ingesta`, `bronze`, `silver`, `gold`, `pruebas` o `mantenimiento` |
| `started_at`, `finished_at` | Hora de inicio y de fin |
| `status` | `ok`, `sin_cambios`, `error`, `omitido` o `fallo` (prueba que encontró filas malas) |
| `rows_read`, `rows_written`, `rows_rejected` | Filas leídas, escritas y rechazadas |
| `detail` | jsonb con el detalle: descartes por motivo, archivos rechazados, muestra de las filas malas de una prueba |

```sql
-- La última corrida, paso por paso
SELECT step, layer, status, started_at, finished_at, rows_read, rows_written, rows_rejected
FROM control.etl_run
WHERE run_id = (SELECT max(run_id) FROM control.etl_run WHERE layer = 'bronze')
ORDER BY started_at;
```

La página «Calidad de los datos» del dashboard muestra la misma tabla, y cada paso también deja su línea en `logs/warehouse.log`:

```text
2026-11-25T06:53:46-0600 INFO warehouse: paso=silver.fact_chart_week estado=ok leidas=10799 escritas=10799 rechazadas=0 duracion=5.8s
2026-11-25T06:53:46-0600 INFO warehouse: prueba=chart_rank_valido ok (0.0s)
```

## 8. Correr la carga dos veces: gold queda igual

```bash
docker compose exec batch /app/.venv/bin/python -m scripts.check_idempotency
```

Corre el orquestador dos veces seguidas y compara, tabla por tabla (bronze, silver, gold y `control.etl_loaded_file`), el número de filas y una huella md5 de todas sus filas. Si la segunda corrida no cambió nada, termina con `OK`. Los resultados están en la sección «Criterios de éxito» del README.

Por qué la segunda corrida no cambia nada:

- **bronze:** las llaves del origen (sha256, archivo + byte, ruta) y `ON CONFLICT DO NOTHING`;
- **silver:** cada paso lee desde su punto de control, que ya avanzó; los upserts solo tocan una fila si su valor cambió;
- **gold:** `song_week_reaction` solo recalcula las parejas que cambiaron, las vistas se reemplazan con la misma definición, el modelo no se reentrena si la huella de los datos es la misma, y las predicciones solo se actualizan si cambian.

La carga también da lo mismo desde cero. Una instalación nueva que carga las 54 semanas del chart desde bronze deja `fact_chart_week`, `dim_song`, `dim_artist`, `song_artist`, `song_uri` y `etl_loaded_file` idénticas, fila por fila, a las del sistema que lleva días corriendo (comparadas por llaves naturales, 25 de noviembre de 2026).
