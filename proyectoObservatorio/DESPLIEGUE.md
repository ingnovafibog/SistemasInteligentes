# Publicación y recuperación del Observatorio

## Entornos y preparación

El servicio SistemasInteligentes de victorious-possibility publica main desde proyectoObservatorio con Railpack y Procfile. El servicio Observatorio del proyecto observatorio-ingnova-staging utiliza mejora/permisos-observatorio. No enviar cambios parciales a ninguna de las dos ramas. Confirmar origen, SHA, estado, dominio, conexión privada a Postgres y cambios pendientes antes de cada publicación.

Usar Python 3.12 y los modelos versionados de scripts/ml_classifier. Validar desde una copia limpia del repositorio con las dependencias de requirements.txt y Node 22.

```sh
env -u DATABASE_URL python -m unittest discover -s tests
node --test tests/*.cjs
```

Definir ADMIN_USERNAME, ADMIN_PASSWORD, COOKIE_SECURE y DATABASE_URL mediante el gestor del entorno. SESSION_SECRET debe ser privada y estable para compartir sesiones. Si falta, se genera una clave efímera por proceso y el reinicio cierra las sesiones. Nunca copiar secretos en el repositorio ni en informes. En una instalación sin archivos locales el backend crea la estructura vacía. La carga de datos es explícita.

## Respaldo y ensayo obligatorios

1. Registrar el SHA estable, identificador del despliegue, hora UTC y recuentos por tabla. Consultar en modo de solo lectura el esquema público, restricciones, secuencias, volumen libre, códigos vacíos y duplicados, clasificaciones revisadas, correcciones e historial.
2. En la red privada, con un usuario autorizado de PostgreSQL 18, generar un volcado completo de la base con pg_dump en formato personalizado. Usar permisos restrictivos y almacenamiento cifrado fuera del repositorio. Registrar la huella SHA-256. Conservar también el esquema y el inventario de propietarios y permisos.
3. Verificar el índice del volcado y restaurarlo en una base PostgreSQL 18 nueva, vacía y aislada con pg_restore --exit-on-error --single-transaction --no-owner --no-acl. No usar la conexión de producción como destino. Cotejar tablas, claves, secuencias, recuentos y contenido de correcciones e historial. Un índice legible por sí solo no acredita recuperabilidad.
4. Apuntar la aplicación candidata únicamente a la copia. El arranque crea tablas y añade columnas faltantes. SQLite utiliza autoincremento y PostgreSQL usa secuencias para productos y palabras clave. El catálogo asigna identificadores bajo bloqueo en PostgreSQL. Revisar project_sources, project_source_history, project_edits, project_edit_history y research_group_aliases. El arranque y la preparación del esquema pueden confirmar DDL incluso antes de la vista previa.
5. Con GRU y Productos verificar primero la vista previa y después dos cargas sobre la copia. Comprobar la unión por HERMES, ausencia de bajas, unicidad, altas clasificadas, datos manuales, conservación de históricos y estabilidad de la segunda carga. Verificar el efecto de grupos acumulados. Conciliar toda divergencia antes de publicar.
6. Comprobar los cambios de producción desde el respaldo. Si los hay, repetir el respaldo y la validación del cambio. Integrar solo el commit probado en main sin reescribir historial. Verificar el SHA en Railway y los logs de inicio. Ejecutar la vista previa en el servicio y confirmar la carga de los dos archivos solo si coincide con el ensayo.
7. Validar /api/health, /api/projects, filtros, búsqueda, fichas, gráficos, importes, CSV y móvil. Probar inicio de sesión, autorización, vista previa y persistencia de una edición controlada. Verificar la inferencia de nuevas altas y contrastar con el entorno aislado. Registrar incidencias de navegador y servidor. No generar proyectos ficticios en producción.

## Recuperación

Ante errores críticos suspender importaciones y escrituras administrativas. Registrar hora, logs, SHA, lotes y cambios confirmados. Si la causa es de aplicación, comprobar compatibilidad del esquema con la versión anterior y redesplegar la versión estable. Conservar las tablas adicionales y verificar de nuevo la lectura y los permisos. Corregir en rama aparte y volver a ensayar.

Si existe daño en datos, obtener un segundo respaldo del estado actual. Restaurar el anterior únicamente en un destino aislado. Conciliar por HERMES las modificaciones posteriores, incluidas ediciones manuales, productos, fuentes, grupos y eventos de auditoría. Preparar reparación transaccional y validarla en la copia. Pedir autorización explícita antes de eliminar información, sustituir la base o ejecutar una recuperación destructiva. No automatizar la restauración sobre producción.
