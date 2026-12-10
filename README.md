# Lazarus

Aplicación local para buscar empleo con IA. Proyecto del programa **AWS re/Start**.

> "Lazarus" es un nombre provisional.

Lazarus busca vacantes en varios portales, las compara con el CV del usuario, escribe cartas de presentación
y muestra qué piden las empresas. Todo corre en la computadora del usuario.

El asistente de IA es elegible en **Configuración → Asistente de IA**:

- **Claude**: la CLI `claude -p` con la suscripción local de Claude Code (opción histórica).
- **ChatGPT (Codex)**: la CLI `codex exec` de OpenAI, autenticada con la suscripción de ChatGPT
  (Plus o Pro). El uso lo cubre el plan de ChatGPT, **sin costo de API aparte**.

Ambos corren localmente, reciben el prompt por stdin y devuelven JSON validado contra un schema.
El resto de la app (búsqueda, score, cartas, entrevistas) no cambia según el proveedor.

> Nota: la suscripción de ChatGPT **no** incluye acceso a la API de OpenAI; por eso Lazarus usa
> Codex CLI (incluido en el plan) y no la API con clave.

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
  SVC --> SRC[sources/<br/>Bright Data · Firecrawl · portales directos]
  SVC --> LLM[lazarus/llm.py<br/>capa de proveedor]
  SVC --> DB[(SQLite<br/>~/.lazarus)]
  SVC --> LOG[runlog<br/>JSONL + tablas]
  SVC --> WK[worker<br/>hilo de tareas]
  LLM --> CC[claude_client] --> CCLI[claude -p] --> CAN[(Claude<br/>suscripción Claude Code)]
  LLM --> CX[codex_client] --> XCLI[codex exec] --> XAN[(ChatGPT<br/>suscripción Plus/Pro)]
  LLM --> OL[ollama_client] --> OHTTP[HTTP localhost:11434] --> OAN[(Ollama<br/>modelos locales)]
  SRC --> BD[(Bright Data API)]
  SRC --> FC[(Firecrawl API)]
  SRC --> PF[(Portales directos:<br/>Get on Board, Himalayas,<br/>Remote OK, Remotive…)]
```

Decisiones principales:

- **Capa de proveedor (`lazarus/llm.py`).** La UI no distingue el asistente: Claude (`claude -p`), ChatGPT/Codex (`codex exec`) y Ollama (HTTP local) exponen la misma interfaz (`make_client`, `health`, `auth_status`, `run`). Se elige en Configuración.
- **Score determinista en Python.** Rápido, repetible y fácil de probar. El asistente de IA solo escribe las razones.
- **Asistente sin herramientas** y en una carpeta temporal vacía; el texto de las vacantes es contenido externo (`claude -p` además se aísla con `--strict-mcp-config`; `codex exec` corre en sandbox de solo lectura).
- **El CV solo sale hacia el asistente de IA elegido** (Claude, Codex u Ollama; con Ollama no sale del equipo). Bright Data, Firecrawl y los portales directos solo reciben rol, ubicación y dominios.
- **Datos fuera del repositorio** (`~/.lazarus`): base SQLite, logs y claves cifradas.

## Funcionalidades por sección

Qué hace la app y dónde (complementa el diagrama de arquitectura: aquel muestra el flujo de datos, este las capacidades).

| Sección | Funcionalidades |
|---|---|
| **Mi CV** | Biblioteca de CVs · Importar skills desde GitHub |
| **Buscar** | Plantillas de búsqueda · Búsquedas monitoreadas · Filtros por idioma y área · Puestos similares |
| **Vacantes** | Afinidad y razones · Ocultar vacantes · CV a medida |
| **Preparar** | Carta de presentación · Simulacro de entrevista (texto) · Guía de salario · Tutor |
| **Analizar** | Chequeo ATS · Mercado y sueldos |
| **Asistente de IA** | Claude (`claude -p`) · ChatGPT/Codex (`codex exec`) · Ollama (HTTP local) |

### Cambios de la versión 0.18.0

- **Vacantes recomendadas: un clic en el nombre del puesto abre su detalle** justo debajo (antes había que tocar la casilla). La tabla pasó a ser una lista donde cada puesto es un botón; la afinidad se muestra con un color (verde ≥60, naranja ≥40), **Abrir** va a la publicación y las casillas de la izquierda siguen para eliminar varias a la vez.

### Cambios de la versión 0.17.0

- **Vacantes recomendadas más claras.** La tabla de arriba es el centro: **Abrir** va directo a la publicación y, al tocar una fila, se muestra el **detalle de esa sola posición** (por qué, empresa, CV a medida, carta, entrevista). Se quitó la larga lista de tarjetas de abajo.
- **Los números ahora cierran.** El resumen reconcilia todo: encontradas = analizadas + las que no se analizaron, con el desglose de por qué no se analizaron (descartadas por prefiltro/tope, no eran vacantes, no se pudieron leer, en revisión). Y se aclara que la tabla muestra las que pasan los filtros.
- **«Me postulé» en CV a medida.** Botón para marcar que te postulaste a esa posición; queda en «Mis postulaciones» con una copia del CV en tu carpeta de aplicaciones.
- **Firma de código (opcional) en el build.** Para evitar el aviso de SmartScreen («editor desconocido»), el instalador se puede firmar con un certificado Authenticode (`SIGN_PFX`); sin certificado, el build no cambia.

### Cambios de la versión 0.16.0

- **Aplicar las sugerencias del ATS al CV, con tu confirmación.** En CV a medida, debajo del chequeo ATS, Lazarus lista las keywords que faltan y te pregunta cuáles **realmente tenés** (con un detalle opcional). Al aplicar, regenera el CV a medida incorporándolas con tus palabras —sin inventar experiencia— y podés volver a chequear el ATS para ver el nuevo puntaje.
- **Indicador de progreso en vivo.** Las tareas en segundo plano (analizar la postulación, generar el CV a medida, chequeo ATS, búsquedas, etc.) ahora muestran un spinner animado con el tiempo transcurrido, y la pantalla se actualiza sola al terminar. Antes el aviso era estático y desconcertaba.

### Cambios de la versión 0.15.0

- **Seguridad (ver FINDINGS.md):** SEC-007 — las URL de vacantes se limitan a http/https (se descartan esquemas como `javascript:`/`data:`); SEC-005 — el workflow de CI fija las actions por SHA, usa token de solo lectura y no persiste credenciales; SEC-006 (parcial) — el build verifica el SHA-256 del runtime embebido y las dependencias tienen topes de versión.
- **Plan de pruebas** (`PLAN_PRUEBAS.md`): plan de auditoría funcional e integral para validar la app de punta a punta (regresión, funcional por sección, integración de proveedores y fuentes, instalador, seguridad, datos/privacidad y no funcional).

### Cambios de la versión 0.14.0

- **Setup del asistente de IA como asistente de primera ejecución (wizard), dentro de la app.** El instalador vuelve a ser **silencioso** (ya no corta la barra de progreso con diálogos). Al abrir Lazarus por primera vez, si el asistente no está conectado, la pantalla de inicio te muestra el **estado de Claude / Codex / Ollama**, te deja **elegir** cuál usar y te guía para **instalarlo y conectarlo** ahí mismo. Como corre con tu usuario, el CLI queda en tu PATH (sin permisos de administrador) y cierra SEC-011.
- **Codex: compatibilidad de versiones (arreglo).** `codex exec` rechazaba `-a` en algunas versiones (`error: unexpected argument '-a' found`). Ahora Lazarus detecta con `codex exec --help` qué flags soporta la versión instalada y solo agrega los que existen (sandbox de solo lectura y sin aprobaciones cuando están disponibles).

### Cambios de la versión 0.13.0

- **Setup del asistente de IA en el instalador (lo que faltaba).** El instalador ahora:
  1. **Detecta y muestra** si tenés Claude CLI, Codex CLI y Ollama.
  2. **Pregunta cuál querés usar** (ChatGPT/Codex, Claude u Ollama).
  3. **Instala el que falte ahí mismo**, en una carpeta fija de la instalación (`…\Lazarus\clis`) con `npm --prefix`, de modo que la app **siempre lo encuentra** (no depende del PATH ni del perfil del administrador, que era el motivo por el que antes seguía diciendo «Falta instalar»).
  4. **Preselecciona** ese proveedor en la app al abrirla.
- La app ahora busca el CLI primero en `…\Lazarus\clis`, y respeta el proveedor elegido en el instalador la primera vez.
- **Ollama como proveedor** ahora se aplica correctamente (antes `apply_settings` solo tomaba Claude/Codex).
- El botón **Instalar** de la pantalla de inicio sigue disponible como respaldo (instala en tu usuario, sin administrador), por si Node/npm no estaba al momento de instalar.
- Nota de seguridad: instalar el CLI por npm desde el instalador corre elevado (SEC-011 queda como riesgo aceptado para este paso), acotado a `…\Lazarus\clis` y a los paquetes oficiales de OpenAI/Anthropic. Las rutas del instalador siguen con ruta completa (SEC-003).

### Cambios de la versión 0.12.0

- **Instalación del asistente de IA desde la app (arreglo).** Si falta Claude Code o Codex, la pantalla de inicio tiene un botón **Instalar** real que corre `npm install -g` **en tu usuario** (no como administrador): así el CLI queda en tu PATH y Lazarus lo encuentra. Antes el instalador lo instalaba como administrador, bajo otro perfil, y la app seguía diciendo «Falta instalar».
- **Endurecimiento de seguridad (ver FINDINGS.md):**
  - **SEC-001:** toda la salida del asistente de IA y de terceros pasa por un filtro (`safe_md`) que neutraliza imágenes Markdown, para que una vacante con inyección de prompt no pueda filtrar datos del CV con una imagen remota.
  - **SEC-011 / SEC-003:** el instalador ya no ejecuta `npm install -g` como administrador (se movió a la app, en contexto de usuario) y usa rutas completas a `powershell.exe`, `where.exe` y `taskkill.exe`.
  - **SEC-002:** `claude -p` se aísla con `--strict-mcp-config` y una configuración MCP vacía (si la versión instalada lo soporta), para que el texto de terceros no pueda usar los servidores MCP del usuario.

### Cambios de la versión 0.11.0

- **Modelos locales (Ollama).** Nuevo asistente en **Configuración → Asistente de IA**: conecta con un servidor Ollama local (`http://localhost:11434`) sin consumir plan ni salir a internet. Se configuran host, modelo y modelo económico para analizar vacantes; el estado muestra la conexión y los modelos disponibles. Aviso: los modelos locales chicos a veces no respetan el formato JSON y pueden fallar en tareas estructuradas.
- **Instalación con permisos de administrador.** El instalador se eleva a administrador, instala en `Archivos de programa` y registra en HKLM (para todos los usuarios). Si no encuentra Claude Code ni Codex, **pregunta de cuál tenés suscripción paga** e instala esa CLI automáticamente (`@anthropic-ai/claude-code` o `@openai/codex`) con npm.
- **Varios CV (biblioteca de CVs).** En **Mi CV**, sección **Mis CVs**: renombrá, activá («Usar») o borrá cada versión del CV, y subí nuevas. El CV activo es el que se usa para puntuar y preparar.
- **Importar skills desde GitHub.** En **Mi CV**, traé tu usuario de GitHub y Lazarus deriva skills de los lenguajes y temas de tus repos, los suma a tu perfil y recalcula los puntajes.
- **Chequeo ATS** en **CV a medida**: simula cómo un sistema ATS lee tu CV frente a la postulación —puntaje 0-100, keywords presentes y faltantes, problemas de formato y sugerencias.
- **Simulacro de entrevista por texto** en **Preparar entrevista**: una entrevista completa, una pregunta a la vez, con nota de 0 a 100 y devolución (fortalezas, mejoras y una versión mejorada) por respuesta, más una nota promedio al final.
- **Búsquedas monitoreadas.** Marcá una plantilla como *monitoreada* y revisala cada tanto desde la sección **Búsquedas monitoreadas**, que recuerda la última fecha de revisión.

### Cambios de la versión 0.10.0

- **Detección del asistente de IA más robusta.** En Configuración, el campo de ruta y un botón **Volver a comprobar** aparecen junto al error si no se encuentra Claude/Codex, más **Reiniciar Lazarus**. La búsqueda automática de Codex cubre más ubicaciones (prefix real de npm, pnpm, winget, Program Files\nodejs).
- **Instalador:** si no hay Claude ni Codex y hay Node/npm, ofrece **instalar Codex automáticamente** (`npm i -g @openai/codex`); si falta Node, guía. Cierre de procesos más robusto (mata el árbol de python/pythonw) para no dejar huérfanos que bloqueen la instalación. La app también cierra su árbol de procesos al salir.
- **Presentación de resultados:** en Vacantes se muestra cuántas se encontraron, cuántas se analizaron y con cuántas hay afinidad; si no hay afinidad, sugiere mejorar el CV/perfil.
- **Eliminar vacantes:** seleccioná filas en la tabla y eliminálas; quedan ocultas en todas las búsquedas (reversible con «Mostrar las ocultas»).
- **Filtro de idioma** de la vacante en la búsqueda y en Vacantes.
- **Filtro por área real:** cada vacante se clasifica por área (tecnología, administración, ventas…); buscando en tecnología no aparecen roles administrativos (p. ej. un «SOC» administrativo). Un toggle permite ver todas las áreas.
- **Plantillas de búsqueda:** guardá un conjunto de filtros y relanzá la búsqueda con un clic.
- **Resultados en preparación:** se conservan solo las 2 búsquedas más recientes.
- **Zona horaria local:** los timestamps se muestran en la hora del equipo (se siguen guardando en UTC).
- **Guía de salario** en Preparar entrevista: sugiere un rango bruto a pedir con datos de mercado recientes de LATAM y conversión aproximada a USD.
- Resguardo del pre-filtro: si ninguna vacante coincide con el CV, no se omiten todas.

### Cambios de la versión 0.9.0

- **Segundo asistente de IA: ChatGPT (Codex).** Elegible en **Configuración → Asistente de IA**, junto a Claude. Usa la suscripción de ChatGPT (Plus/Pro) vía `codex exec`, sin costo de API aparte.
- **Selección de modelo.** El modelo de Claude ahora es **Sonnet** por defecto (antes tomaba el default de la CLI). En Configuración se puede elegir entre Opus, Sonnet y Haiku —o un identificador específico— y un **modelo económico aparte para analizar vacantes** (Haiku por defecto), que es la parte de alto volumen.
- **Optimización de tokens en la búsqueda.** Un **pre-filtro por reglas** (coincidencia de skills del CV) decide qué vacantes analiza la IA, con un **tope configurable** de vacantes analizadas por búsqueda (`[search] max_analyze`). Las que quedan fuera se marcan como *omitidas* y se pueden analizar después con un botón. Repetir una búsqueda reciente (**Buscar de nuevo**) ahora **pide confirmación** antes de volver a consumir plan.
- **Puestos similares.** El término de búsqueda se expande a puestos relacionados (por ejemplo, «SOC» incluye «security analyst» y «analista de seguridad»), con un mapa curado por defecto y la opción de sugerir más con IA. Se controla con dos casillas en el formulario de búsqueda.
- **Instalador.** Verifica si el equipo tiene Claude Code o Codex; si no hay ninguno, avisa pero permite continuar.
- Se retiraron los feeds específicos de desarrollo (Remote Frontend/Backend/Java Jobs) del buscador.

### Cambios de la versión 0.8.0

En **Buscar empleo → Más portales conectados directamente** están disponibles estas fuentes:
Get on Board, Himalayas, Remote OK, Remotive, Jobicy y We Work Remotely (general y programación).
Se activan por defecto si son compatibles con la modalidad y el área del trabajo. Puedes desmarcarlas
y cambiar el límite de vacantes por fuente (25 por defecto). Get on Board también admite posiciones
presenciales e híbridas; las otras fuentes publican empleo remoto.

> Los feeds específicos de desarrollo (Remote Frontend/Backend/Java Jobs) se retiraron en una versión posterior.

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
3. En **Configuración → Asistente de IA**, elija el proveedor e inicie sesión:
   - **Claude**: botón **Iniciar sesión en Claude** (requiere [Claude Code](https://claude.com/download) 2.1.41+).
   - **ChatGPT (Codex)**: botón **Iniciar sesión en ChatGPT** (requiere [Codex CLI](https://developers.openai.com/codex/cli/),
     instalable con `npm i -g @openai/codex`, y una suscripción de ChatGPT Plus/Pro).
4. En **Configuración**, pegue las claves de Firecrawl y Bright Data.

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
lazarus/llm.py            capa de proveedor: elige y despacha a Claude o Codex
lazarus/claude_client.py  puerta a claude -p (prompts/ y schemas/)
lazarus/codex_client.py   puerta a codex exec (mismos prompts/ y schemas/)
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
