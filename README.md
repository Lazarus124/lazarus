# Lazarus

Aplicación local para buscar empleo con IA. Proyecto del programa **AWS re/Start**.

> "Lazarus" es un nombre provisional.

Lazarus busca vacantes en varios portales, las compara con el CV del usuario, escribe cartas de presentación
y muestra qué piden las empresas. Todo corre en la computadora del usuario. La IA es **Claude**, mediante
`claude -p` y la suscripción local de Claude Code.

**Lazarus nunca aplica a una vacante.** El usuario aplica en el portal original.

## Funciones (MVP)

| Función | Descripción |
|---|---|
| CV | Carga un CV en PDF o DOCX. Claude extrae skills, seniority, idiomas y roles. |
| Corrección del perfil | Edita habilidades, puestos, idiomas, nivel y resumen sin subir el CV otra vez. Guarda el perfil y recalcula la afinidad por separado. Reconoce equivalencias como networking/redes. |
| Búsqueda | Bright Data (LinkedIn Jobs, Indeed, Glassdoor) y Firecrawl (lista configurable de portales: Computrabajo, OCC, Bumeran, Get on Board…). Sin duplicados. |
| Ubicación | Ciudad o región y varias zonas/localidades libres. Obligatoria en la interfaz salvo búsqueda solo remota. Opción de agregar la ubicación al texto de búsqueda. |
| Selección de portales | Área del trabajo, prioridad para portales especializados, consultoras regionales y opción de incluir bolsas gubernamentales. |
| APIs y feeds públicos | Get on Board, Himalayas, Remote OK, Remotive, Jobicy y We Work Remotely (general y programación). Sin claves ni consumo de Bright Data/Firecrawl. |
| Ranking | Claude analiza cada vacante. Python calcula un score de 0 a 100. Claude explica las 10 mejores. |
| Carta | Claude escribe una carta con hechos del CV. El usuario la edita y la descarga en DOCX. |
| Mercado | Top skills, brecha CV vs mercado, seniority, modalidad y salarios publicados. |
| Actividad y diagnóstico | Cada acción tiene un `run_id`. Logs con pasos, tiempos, consumo y errores. Vista de rendimiento. |
| Configuración | Claves de API cifradas (DPAPI en Windows), datasets de Bright Data, dominios, sesión de Claude. |

## Arquitectura

```mermaid
flowchart LR
  UI[Streamlit<br/>views/] --> SVC[lazarus/services.py]
  SVC --> SRC[sources/<br/>Bright Data · Firecrawl]
  SVC --> CC[claude_client]
  SVC --> DB[(SQLite<br/>~/.lazarus)]
  SVC --> LOG[runlog<br/>JSONL + tablas]
  CC --> CLI[claude -p] --> AN[(Claude<br/>suscripción)]
  SRC --> BD[(Bright Data API)]
  SRC --> FC[(Firecrawl API)]
```

Decisiones principales:

- **Score determinista en Python.** Rápido, repetible y fácil de probar. Claude solo escribe las razones.
- **Claude sin herramientas** y en una carpeta temporal vacía. El texto de las vacantes es contenido externo.
- **El CV solo sale hacia Claude.** Bright Data y Firecrawl solo reciben rol, ubicación y dominios.
- **Datos fuera del repositorio** (`~/.lazarus`): base SQLite, logs y claves cifradas.

### Cambios de la versión 0.10.0

- **Sin procesos huérfanos**: cada proceso que abre Lazarus (Claude Code incluido) queda registrado y se
  cierra con todo su árbol. «Cerrar Lazarus» (ahora siempre visible) cierra todo de forma ordenada. Instalado,
  Lazarus se cierra solo cuando no queda ninguna pestaña abierta ni tareas en curso durante 3 minutos
  (`[app] auto_close_minutes`). El instalador y el desinstalador buscan y cierran el servidor, los Python que
  ejecutan Lazarus (desde la carpeta instalada o desde otra) y los Claude Code que lanzó, aunque hayan
  quedado huérfanos; si algo sigue abierto, avisan y permiten reintentar (`installer/stop_lazarus.ps1`).
- **Resumen en Vacantes**: «Sobre un total de X vacantes encontradas, tu perfil tiene afinidad con Y», con el
  detalle de revisadas, no ofertas, repetidas, sin revisar, ocultas por filtros y eliminadas. La afinidad se
  cuenta desde `[search] affinity_min` (50). Si ninguna alcanza ese puntaje, aparece un aviso con lo que
  más piden esas vacantes y accesos a Mi CV, Qué pide el mercado y el Tutor.
- **Eliminar vacantes**: casillas en la tabla para elegir vacantes y eliminarlas. Se recuerdan por URL y por
  puesto + empresa + país: no se vuelven a mostrar ni a revisar con Claude aunque otra búsqueda las traiga.
  Se pueden restaurar desde el filtro de ocultas.
- **Filtro de idioma**: en Buscar se indica el nivel de español, inglés y portugués (tomado del CV). Se
  ocultan las vacantes que exigen como obligatorio un idioma o un nivel que no tienes. Claude ahora extrae
  los idiomas requeridos y el área de cada vacante.
- **Área del trabajo**: el área se elige junto al puesto y guía los puestos similares. En Tecnología, una
  sigla ambigua como «SOC» se busca como «SOC Analyst» / «Analista SOC»; los títulos claramente de otra
  área se descartan antes de Claude, y las vacantes que Claude clasifica en otra área (por ejemplo, SOC 2
  de auditoría) no se muestran.
- **Hora local**: logs (un archivo por día local, horas con su diferencia horaria), pantallas y el consumo
  mensual usan la zona horaria del equipo. La base sigue guardando en UTC.
- **Resultados en preparación**: se recuerdan solo las dos búsquedas más recientes; los resultados que el
  proveedor ya no conserva se descartan con un aviso, y lo recuperado pasa por los mismos filtros.
- **Plantillas de búsqueda**: «Guardar estos filtros como plantilla» y «Cargar». Los períodos («Última
  semana») se cuentan desde el día en que buscas.
- **Remuneración en Preparar entrevista**: busca encuestas y portales de sueldos de los últimos 6 meses
  (Firecrawl) y sueldos publicados en vacantes similares; Claude propone el rango bruto y cuánto pedir, con
  las fuentes. Selector de moneda con conversión (cotización oficial de referencia de ExchangeRate-API,
  guardada 12 horas).

### Cambios de la versión 0.9.0

- **Fuentes**: se quitaron Remote Java Jobs, Remote Backend Jobs y Remote Frontend Jobs.
- **Modelo de IA**: Lazarus ya no usa el modelo predeterminado de Claude Code (Fable). Por defecto usa
  **Sonnet** (`--model sonnet`). En **Configuración → Modelo de IA** se elige entre Sonnet, Haiku, Opus,
  Fable, el predeterminado de Claude Code u otro identificador. Se puede asignar un modelo aparte para
  revisar vacantes (la tarea que más consume); Haiku es una buena opción.
- **Menos tokens por búsqueda**:
  - `claude -p` corre con un prompt de sistema corto (`--system-prompt`) en lugar del de Claude Code.
    Si la versión instalada no admite la opción, Lazarus la desactiva sola.
  - Cada vacante se envía compactada y con un máximo de 8.000 caracteres (`max_job_chars`).
  - Antes de enviar una vacante a Claude se descartan las que no tienen relación con el puesto
    (ni en el título ni en la descripción). Se puede desactivar en Buscar o con `title_filter`.
  - La revisión de vacantes ya no se reintenta sola. Cuando algo falla, Lazarus muestra un aviso con
    el consumo estimado (tokens, según el promedio real de las últimas revisiones) y pregunta si
    reintentar. Lo mismo para fuentes con error y para repetir una búsqueda reciente.
  - El resumen de la búsqueda muestra los tokens consumidos (si Claude Code los informa).
- **Puestos similares**: el término buscado se analiza (diccionario local y, una vez por término,
  Claude) y se proponen puestos equivalentes. Ejemplo: «SOC» → SOC Analyst, Security Analyst,
  Analista SOC, Analista de Ciberseguridad. Se pueden quitar o agregar. LinkedIn, Indeed y los portales
  los buscan en una sola consulta con `OR` (sin multiplicar el consumo); Get on Board y Himalayas
  consultan cada puesto; los feeds se filtran con todos.
- **Instalador**: al terminar verifica Claude Code con `python -m lazarus.preflight` (versión 2.1.41
  o posterior y sesión iniciada, sin consumir el plan). Si falta, ofrece instalarlo con el instalador
  oficial (`irm https://claude.ai/install.ps1 | iex`, sin permisos de administrador).

### Cambios de la versión 0.8.0

En **Buscar empleo → Más portales conectados directamente** se agregaron estas diez fuentes:
Get on Board, Himalayas, Remote OK, Remotive, Jobicy, We Work Remotely (general y programación),
Remote Frontend Jobs, Remote Backend Jobs y Remote Java Jobs. Se activan por defecto si son
compatibles con la modalidad y el área del trabajo. Puedes desmarcarlas y cambiar el límite de
vacantes por fuente (25 por defecto). Get on Board también admite posiciones presenciales e híbridas;
las otras fuentes publican empleo remoto.

Solo se envían palabras de búsqueda y filtros de país a estos portales. Nunca el CV ni su perfil.
Las búsquedas directas no consumen Bright Data o Firecrawl; la revisión de cada nueva vacante
continúa usando Claude. Se conservan los enlaces originales y se muestra el nombre del portal.
Los feeds pueden cubrir solo publicaciones recientes y algunas descripciones vienen abreviadas.

Se filtra por las restricciones geográficas que informa cada fuente, distinguiendo remoto mundial,
países/regiones admitidos y ubicaciones sin confirmar. Un dato ausente no se convierte en un país
confirmado. Las vacantes con restricciones conocidas de otro país se excluyen. Los avisos que no
confirman países lo indican en el ranking; revisa siempre las condiciones del aviso original.
Las URLs repetidas se unifican, incluso entre los feeds general y de programación de WWR.

Las respuestas se guardan en SQLite: una hora para la mayoría y seis horas para Remotive, cuyo
feed se reutiliza entre distintas consultas. Forzar una búsqueda no saltea esa caché. Los datos de
vacantes públicas se actualizan al volver a encontrarlas; las fechas de vencimiento confirmadas se
respetan en el ranking. Los fallos de una fuente no interrumpen las demás.

La búsqueda de Get on Board requiere `expand` como un arreglo JSON y rechaza combinar
`country_code` con `remote`; el filtro restante se aplica localmente. Si su respuesta no trae
`public_url`, se obtiene el enlace de su feed oficial por el identificador de la vacante.
Remote Java Jobs usa `feed.xml` (la dirección `feed.xm` está incompleta).

Referencias de los proveedores: [Get on Board](https://www.getonbrd.com/api-doc),
[Himalayas](https://himalayas.app/docs/remote-jobs-api), [Remote OK](https://remoteok.com/api),
[Remotive](https://github.com/remotive-com/remote-jobs-api), [Jobicy](https://github.com/Jobicy/remote-jobs-api) y
[We Work Remotely](https://weworkremotely.com/remote-job-rss-feed).

### Cambios de la versión 0.7.1

En **Corregir mi perfil**, **Guardar perfil** conserva los cambios sin recalcular los puntajes.
**Recalcular afinidad** es un botón independiente que usa el último perfil guardado y no llama a la IA.
Las vacantes muestran un aviso mientras los puntajes anteriores no estén actualizados.

Indeed requiere elegir un país concreto; con «Cualquier país» queda desactivado y no envía una
petición inválida al proveedor. Si una consulta de LinkedIn, Indeed o Glassdoor tarda más que el tiempo
de espera local, se conserva su referencia en la base. En **Buscar empleo → Resultados en preparación**,
**Volver a consultar resultados** recupera esa misma consulta sin volver a disparar la búsqueda.
Los resultados se agregan a la búsqueda original y continúan con su análisis habitual.

### Cambios de la versión 0.7.0

En **Mi CV → Corregir mi perfil** puedes editar lo que Lazarus interpretó. El documento original
se conserva; después de guardar puedes recalcular el ranking con el botón independiente.
No se hace otra llamada a la IA para guardar el perfil o recalcular su afinidad.
Al actualizar desde una versión anterior se recalculan las afinidades guardadas para aplicar las
equivalencias de habilidades, también a las vacantes que ya estaban en la base.

En **Buscar empleo**, escribe ciudad o región y, si necesitas varias alternativas, una zona o localidad
por línea (hasta 10). Las búsquedas de la interfaz que incluyen presencial o híbrido exigen una ubicación
y solo muestran ofertas con una coincidencia de ubicación confirmada; las remotas no necesitan
coincidir con una ciudad. Si escribes zonas, se filtra por esas zonas y la ciudad se usa como contexto
de la consulta. La comparación es por nombres completos, sin geocodificación: «Zona Norte» no incluye
automáticamente cada municipio. Puedes escribir los municipios concretos como alternativas.
Las búsquedas antiguas conservan su alcance original.

El área **Tecnología** consulta primero Get on Board y después los portales generales, con un límite
compartido de páginas por ubicación. Las otras áreas usan portales generales y los especializados
que agregues para esa área. Puedes agregar portales indicando país, tipo y área.
Cada zona genera consultas adicionales; el consumo estimado contempla zonas y prioridad de portales.

Se agregaron [Manpower Argentina](https://talento.manpower.com.ar/vacantes),
[Manpower México](https://talento.manpower.com.mx/vacantes),
[Manpower Chile](https://manpowerchile.zohorecruit.com/jobs/Manpowergroup),
[Randstad Argentina](https://www.randstad.com.ar/trabajos/) y
[Adecco Argentina](https://empleo.adecco.com.ar/).
Los portales gubernamentales se incluyen solo si activas esa opción: [Portal Empleo de Argentina](https://portalempleo.gob.ar/home),
[Portal del Empleo de México](https://www.empleo.gob.mx/ocupate.do),
[Buscador de Empleo de Colombia](https://buscadordeempleo.gov.co/) y
[Bolsa Nacional de Empleo de Chile](https://www.bne.cl/ofertas).
Se buscan únicamente páginas públicas e indexadas; una oferta detrás de un inicio de sesión no se puede leer.

## Instalar en Windows

1. Descargue `Lazarus-Setup-<versión>.exe` (ver *Releases*) y ejecútelo. No necesita permisos de administrador.
   SmartScreen puede advertir que no está firmado: **Más información → Ejecutar de todas formas**.
2. Abra **Lazarus** desde el menú Inicio. El navegador abre la app.
3. Si no hay sesión de Claude, use el botón **Iniciar sesión en Claude**.
4. En **Configuración**, pegue las claves de Firecrawl y Bright Data.

Requisito aparte: [Claude Code](https://claude.com/download) 2.1.41 o superior.

## Desarrollo

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py               # http://localhost:8501
pytest -q                          # sin red y sin claude (usa fakes)
```

Las claves se cargan en **Configuración**. Para desarrollo también se pueden poner en `.env` (ver `.env.example`).
Nunca suba `.env`, bases de datos, logs ni CV reales.

### Construir el instalador

Desde Linux, con `nsis`, `zip`, `curl` y `python3`:

```bash
installer/build.sh
```

El script descarga Python 3.12 para Windows (python-build-standalone), instala las librerías `win_amd64`,
comprime la app y genera `dist/Lazarus-Setup-<versión>.exe`.

### Firmar el instalador para distribuirlo

Después del build, desde PowerShell en Windows, usa `installer/sign.ps1`. Requiere SignTool
(Windows SDK) y un certificado de firma de código emitido por una autoridad confiable, con su
clave accesible mediante el token o servicio del proveedor en el almacén Personal de Windows.
No requiere exportar la clave privada ni guardar contraseñas en el repositorio.

```powershell
# Ver los certificados de firma disponibles y sus huellas públicas.
Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert | Select-Object Subject, Thumbprint, NotAfter

# Reemplaza la huella por la del certificado contratado.
.\installer\sign.ps1 -Installer .\dist\Lazarus-Setup-0.6.0.exe -CertificateThumbprint 'HUELLA_DEL_CERTIFICADO'

# Verificar un instalador recibido o preparado para publicar.
.\installer\sign.ps1 -Installer .\dist\signed\Lazarus-Setup-0.6.0.exe -VerifyOnly
```

El script firma una copia con SHA-256 y sello de tiempo RFC 3161, verifica su firma y genera
`dist/signed/Lazarus-Setup-<versión>.exe` con un archivo `.sha256`. Solo ese `.exe` verificado se
publica; el original queda disponible para pruebas. Si falla la firma o la verificación, no se
genera el instalador final. No se reemplazan archivos de salida existentes.

Usa `-CertificateStore LocalMachine` si el proveedor instaló el certificado para el equipo,
o `-SignToolPath` para seleccionar otra instalación de SignTool. Los servicios de firma en la
nube que no exponen el certificado al almacén de Windows necesitan su integración específica.

Mantén la misma identidad de editor en cada versión. Firmar permite acumular reputación,
pero SmartScreen todavía puede advertir sobre versiones nuevas. No hace falta comprar un
certificado EV solo por SmartScreen ni crear un certificado autofirmado para distribución pública.
Consulta las [opciones de firma de Microsoft](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/code-signing-options)
y la [documentación de SignTool](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool).

## Estructura

```
app.py, views/            UI de Streamlit (sin lógica de negocio)
launcher.py               lanzador de Windows (una instancia, solo 127.0.0.1)
lazarus/services.py       casos de uso que llama la UI
lazarus/claude_client.py  única puerta a claude -p (prompts/ y schemas/)
lazarus/sources/          Bright Data y Firecrawl
lazarus/normalize.py      URLs, skills canónicas y duplicados
lazarus/scoring.py        score determinista
lazarus/metrics.py        métricas de mercado
lazarus/runlog.py         logs de corridas y pasos
lazarus/secrets.py        claves cifradas (DPAPI)
data/domains_base.toml    lista base de portales
installer/                NSIS, script de build e ícono
tests/                    pytest
```

## Troubleshooting

1. Copie el `run_id` del mensaje de error.
2. Abra **Actividad y diagnóstico** y busque la corrida. Lea el paso con estado `error`.
3. Si la causa no está clara, active el **modo debug** en Configuración y repita la acción.
4. Exporte la corrida (ZIP) si necesita ayuda.

ADVERTENCIA: el modo debug guarda el texto del CV en `~/.lazarus/logs/debug/`. Desactívelo al terminar.

## Hoja de ruta

| Fase | Función |
|---|---|
| 2 | Mejoras al CV |
| 3 | Tracker de vacantes |
| 4 | Preparación de entrevista |
| 5 | Sincronización del perfil de LinkedIn |

## Estado

MVP en pruebas. Pendientes: `dataset_id` de Indeed y Glassdoor, y validar el mapeo de campos de Bright Data
con respuestas reales.
