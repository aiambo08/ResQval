# Ingesta de posiciones y plano del recinto

Cómo entran en ResQval las posiciones de los pases (público y personal), qué se hace con los datos dudosos y cómo se carga el plano.

## Enviar posiciones

Se activa con `RESQVAL_INGEST_TOKEN` (16 caracteres o más). Ese token solo sirve para enviar lecturas: no da acceso a la sala.

```sh
curl -X POST https://<servidor>/api/ingest/positions \
  -H "Authorization: Bearer $RESQVAL_INGEST_TOKEN" -H "Content-Type: application/json" \
  -d '{"readings": [{"id": "PASE-0001", "t": 1782000000, "lat": 40.4362, "lon": -3.5995, "acc": 6}]}'
```

| Campo | Obligatorio | Significado |
|---|---|---|
| `id` | sí | Identificador del pase o dispositivo (hasta 64 caracteres) |
| `lat`, `lon` | sí, o `x`, `y` | Coordenadas GPS (el recinto debe estar georreferenciado) |
| `x`, `y` | sí, o `lat`, `lon` | Metros en el plano del recinto (balizas, UWB, tornos) |
| `t` | no | Hora de la medida en segundos Unix. Sin ella, la de llegada |
| `level` | no | Planta. El GPS no la sabe: tiene que darla la baliza, el torno o el barómetro |
| `acc` | no | Precisión en metros |

Máximo 10 000 lecturas o 4 MB por petición. La respuesta cuenta qué pasó con cada una:

```json
{"result": {"received": 1000, "accepted": 962, "duplicate": 21, "jump": 9, "inaccurate": 8}}
```

Si el `id` está puesto en la ficha de una persona del personal, la lectura mueve a esa persona en el plano y no cuenta como público. El personal también puede compartir su **ubicación en directo** con el bot de Telegram: no necesita ningún aparato.

## Duplicados y datos erróneos

Cada lectura pasa por estos filtros, en este orden. Una lectura mala nunca descarta el lote, y cada motivo tiene su contador en la sala (*Aforo → Calidad de los datos*).

| Problema | Contador | Qué se hace |
|---|---|---|
| Ilegible, sin posición, o GPS en (0, 0) | `invalid` | Se descarta |
| Hora en milisegundos | — | Se corrige |
| Hora más de 10 s adelantada | `future` | Se descarta: el reloj del aparato está mal |
| Más de 2 min de antigüedad | `stale` | Se descarta |
| Precisión peor que 60 m | `inaccurate` | Se descarta |
| Misma lectura reenviada | `duplicate` | Se cuenta una vez |
| Llega después de otra más reciente | `late` | Se descarta |
| Salto imposible (más de 7 m/s; 12 m/s el personal) | `jump` | **Se retiene**: solo se acepta si la lectura siguiente confirma el sitio nuevo |
| Ruido en el borde de dos zonas | — | Cambia de zona con dos lecturas seguidas en la nueva |
| Pase que deja de emitir | *pases sin señal* | Deja de contar a los 90 s |
| Más de 9 personas/m² en un punto | *dato poco creíble* | **No se oculta**: se alerta y se pide comprobarlo en persona |

El criterio de fondo: un dato dudoso no debe mover el mapa, pero una posible aglomeración nunca se silencia.

## Aforo, mapa de calor y alertas

- El mapa de calor cuenta personas en casillas de 5 × 5 m. Se mira **el punto más lleno** de cada zona, no la media: un aplastamiento ocurre en una esquina de una zona que en conjunto parece vacía.
- Hay alerta cuando el límite se mantiene 10 s, y **previsión** cuando, al ritmo de los dos últimos minutos, se llegaría al límite en 8 min o menos.
- Límites por defecto: 2 (densa), 4 (alta) y 5 (crítica) personas/m². Son valores orientativos de la bibliografía: **los definitivos los fija el plan de autoprotección del recinto** (`density_limits`).
- Si solo parte del público lleva pase, `tracked_ratio` corrige el recuento (0.25 = lo lleva uno de cada cuatro).
- Se guarda el aforo por zona y minuto (descarga en CSV), nunca durante la demostración.

## Privacidad

- Del público no se guarda ninguna posición individual en disco. En memoria, el identificador del pase se sustituye por un hash con una sal que cambia en cada arranque.
- Aun así, seguir la posición de los asistentes es un tratamiento de datos personales de alto riesgo. Antes de usarlo con público real hace falta una evaluación de impacto (EIPD), informar a los asistentes y una base legal. Ver las [orientaciones de la AEPD](https://www.aepd.es/guides/wi-fi-tracking-technologies-guidance-for-data-controllers.pdf).

## Cargar el plano

Dirección lo cambia desde la sala (*Plano → Recinto*), siempre con vista previa. No se puede cambiar si hay avisos abiertos en zonas que desaparecerían.

1. **Buscar un recinto real.** Trae de OpenStreetMap el contorno, el césped y las puertas. OpenStreetMap no tiene plantas ni sectores: se generan a partir de los números que indiques y quedan marcados como aproximados. Sirve para empezar en un minuto, no sustituye al plano oficial. La atribución «© colaboradores de OpenStreetMap» es obligatoria (licencia ODbL).
2. **Subir el plano oficial en GeoJSON** (se exporta desde QGIS, y desde CAD o BIM con un conversor). Un polígono por zona, en longitud/latitud o en metros, con estas propiedades:

   | Propiedad | Ejemplo |
   |---|---|
   | `name` | `"Sector 112"` |
   | `level` | `1` (o `"0;1"` en una escalera que une dos plantas) |
   | `capacity` | `480` |
   | `kind` | `grada`, `paso`, `acceso`, `pista`, `stairs`, `elevator`… |
   | `aliases` | `"fondo sur, grada joven"` (otras formas de llamarla) |

3. **Ejemplos**: un festival y un estadio de tres plantas.

El tiempo de llegada se calcula andando por el plano: rodea lo que no se comunica, usa las escaleras y va más lento donde hay más gente. Si no hay posición en vivo, parte de la zona habitual de la persona (icono hueco).
