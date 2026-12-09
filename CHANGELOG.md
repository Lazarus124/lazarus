# Changelog — Lazarus

Registro de versiones y tareas realizadas, de la **0.8.0** a la **0.14.0**.

El desarrollo de estas versiones se realizó con **Claude Opus 4.8**. La auditoría de
seguridad asociada (rondas R1 → R5) está en [`FINDINGS.md`](./FINDINGS.md).

> Nota: los datos del usuario (`~/.lazarus`: SQLite, logs y claves cifradas) y los
> instaladores (`.exe` de ~109 MB) no se versionan en el repositorio.

---

## 0.14.0
- Setup del asistente de IA movido a un **asistente de primera ejecución (wizard) dentro de la app**: muestra el estado de Claude / Codex / Ollama, deja elegir e instala/conecta con el usuario. El **instalador vuelve a ser silencioso** (sin diálogos que corten la barra de progreso). Como el CLI se instala en contexto de usuario, cierra SEC-011.
- **Codex: compatibilidad de versiones.** `codex exec` detecta con `--help` qué flags soporta la versión instalada y solo agrega los existentes (arregla `error: unexpected argument '-a' found`).

## 0.13.0
- El instalador **detecta y muestra** si hay Claude CLI / Codex CLI / Ollama, **pregunta** cuál usar e **instala** el que falte en `…\Lazarus\clis` (`npm --prefix`), y **preselecciona** el proveedor en la app.
- La app busca el CLI primero en `…\Lazarus\clis`.
- **Ollama como proveedor** se aplica correctamente (antes `apply_settings` solo tomaba Claude/Codex).
- Botón **Instalar** de la pantalla de inicio como respaldo (contexto de usuario).

## 0.12.0
- **Instalación del CLI desde la app** (botón real, `npm install -g` en contexto de usuario): arregla el caso en que el CLI quedaba bajo el perfil del administrador y la app seguía diciendo «Falta instalar».
- **Endurecimiento de seguridad** (ver `FINDINGS.md`): SEC-001 (`safe_md` neutraliza imágenes Markdown en la salida del modelo), SEC-002 (aislamiento MCP de `claude -p`), SEC-003 (rutas completas en el instalador), SEC-011 (sin `npm` elevado).

## 0.11.0
- **Modelos locales (Ollama)** como tercer asistente, sin consumir plan ni salir a internet.
- **Biblioteca de CVs**: renombrar, activar, borrar y subir varias versiones del CV.
- **Importar skills desde GitHub** (lenguajes y temas de los repos → perfil + re-puntaje).
- **Chequeo ATS** en CV a medida (puntaje 0–100, keywords presentes/faltantes, formato, sugerencias).
- **Simulacro de entrevista por texto** (pregunta a pregunta, nota 0–100 y devolución, promedio final).
- **Búsquedas monitoreadas** (marcar una plantilla y revisarla cada tanto).
- Instalador con permisos de administrador y pregunta de suscripción (revisado en versiones siguientes).

## 0.10.0
- **Detección del asistente más robusta** (campo de ruta, «Volver a comprobar», «Reiniciar Lazarus»; más ubicaciones de Codex).
- Instalador: ofrece instalar Codex si hay Node/npm; cierre del árbol de procesos para no dejar huérfanos.
- **Presentación de resultados** en Vacantes: encontradas / analizadas / con afinidad; sugiere mejorar el CV si no hay afinidad.
- **Eliminar vacantes** (ocultar reversible), **filtro de idioma**, **filtro por área real** (p. ej. un «SOC» administrativo no aparece en tecnología).
- **Plantillas de búsqueda**, resultados en preparación acotados a 2, **zona horaria local** (almacenamiento en UTC).
- **Guía de salario** en Preparar entrevista (rango bruto de mercado LATAM + conversión aproximada a USD).
- Resguardo del pre-filtro: si ninguna vacante coincide con el CV, no se omiten todas.

## 0.9.0
- **Segundo asistente: ChatGPT (Codex)** vía `codex exec` (suscripción de ChatGPT, sin costo de API aparte).
- **Selección de modelo**: Claude en **Sonnet** por defecto, con **modelo económico aparte (Haiku)** para analizar vacantes (la parte de alto volumen).
- **Optimización de tokens**: pre-filtro por reglas + tope configurable de vacantes analizadas; confirmación antes de repetir una búsqueda reciente.
- **Puestos similares**: expansión del término de búsqueda (mapa curado + opción con IA).
- Instalador verifica Claude/Codex; se retiran los feeds específicos de desarrollo (Remote Frontend/Backend/Java Jobs).

## 0.8.0
- **Portales conectados directamente**: Get on Board, Himalayas, Remote OK, Remotive, Jobicy y We Work Remotely (general y programación), activados por defecto según modalidad y área, con límite de vacantes por fuente.
- Filtrado por **restricciones geográficas** informadas por cada fuente (remoto mundial / países admitidos / sin confirmar); unificación de URLs repetidas.
- **Caché SQLite** (1 h general, 6 h Remotive); los fallos de una fuente no interrumpen las demás.
- Privacidad: a estos portales solo se envían términos de búsqueda y país — **nunca el CV ni su perfil**.
