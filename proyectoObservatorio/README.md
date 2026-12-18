# Observatorio de Investigación UNAL Bogotá

Proyecto grupal para visualizar, filtrar, clasificar y gestionar información de proyectos de investigación de la Universidad Nacional de Colombia, Sede Bogotá.

El sistema parte de reportes en Excel, construye una base de datos y expone un dashboard web con filtros, tarjetas, tabla de proyectos, gráficas e importación de datos.

## Objetivo

Desarrollar una plataforma web que permita:

- Consultar proyectos de investigación de forma organizada.
- Filtrar proyectos por departamento, año, estado y categoría.
- Preparar los datos para un modelo de clasificación automática.
- Actualizar la base desde los reportes GRU y Productos.
- Revisar y ajustar manualmente la clasificación de proyectos cuando sea necesario.
- Trabajar en local con SQLite y en Railway con PostgreSQL.

## Estructura del proyecto

```text
investigacion-unal/
├── index.html                
├── css/
│   └── styles.css              
├── js/
│   └── app.js                
├── backend/
│   └── main.py                
├── data/
│   ├── raw/                   
│   ├── processed/              
│   └── dashboard/             
├── scripts/
│   ├── limpieza.py            
│   ├── build_database.py
│   ├── update_from_excel.py
│   └── ml_classifier/
├── requirements.txt          
├── Procfile                  
└── README.md
```

## Despliegue y datos locales

Consultar [publicación y recuperación](DESPLIEGUE.md). Los reportes, bases, exportaciones y copias de seguridad quedan fuera de Git. Para poblar una instalación limpia, importar GRU y Productos desde la administración o usar el comando de carga inicial documentado más abajo. PostgreSQL no se rellena automáticamente desde una base SQLite.

## Ejecución local recomendada

La forma recomendada de ejecutar el proyecto es usando el backend FastAPI. De esta manera, el dashboard lee y escribe información en la base SQLite local.

```bash
venv/bin/pip install -r requirements.txt
venv/bin/python -m uvicorn backend.main:app --reload --host 127.0.0.1 --port 8000
```

Alternativamente, para abrir el proyecto automáticamente en tu navegador:

```bash
python run.py
```

Luego abrirá:

```text
http://localhost:8000
```

## Acceso y permisos

El catálogo es público. La API exige una sesión de administrador para crear proyectos, guardar clasificaciones manuales e importar reportes Excel.

Antes de desplegar, configure estas variables de entorno con valores seguros:

```bash
export ADMIN_USERNAME="admin"
export ADMIN_PASSWORD="una-contrasena-segura"
export SESSION_SECRET="una-clave-aleatoria-larga"
export COOKIE_SECURE="true" # usar en HTTPS/producción
```

Para facilitar pruebas locales, si no se definen variables se usan `admin` / `admin123`. No use estas credenciales predeterminadas en producción.

Si el entorno virtual no está creado, se puede crear con:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

## Endpoints principales

| Método | Endpoint | Descripción |
|--------|----------|-------------|
| GET | `/api/projects` | Lista los proyectos |
| POST | `/api/auth/login` | Inicia una sesión de administrador |
| POST | `/api/auth/logout` | Cierra la sesión actual |
| POST | `/api/projects/import-excel` | Previsualiza o confirma una actualización desde uno o más reportes institucionales |
| PATCH | `/api/projects/{id}/classification` | Guarda una clasificación manual individual |
| PATCH | `/api/projects/{id}/catalog` | Guarda grupos y categorías de protección revisados |
| PATCH | `/api/research-groups` | Renombra o unifica grupos, también para importaciones futuras |
| GET | `/api/categories` | Lista categorías, subcategorías y estados |
| GET | `/api/health` | Verifica que el backend esté activo |

## Ejecución estática

También es posible ejecutar solo el frontend:

```bash
python3 -m http.server 8080
```

Luego abrir:

```text
http://localhost:8080
```

Tras una importación local, el dashboard puede usar el archivo `data/dashboard/proyectos_from_db.json` como respaldo. Sirve para consultar la información, pero la importación de Excel y los cambios de clasificación requieren el backend.

## Importación principal

**Actualizar Excel** admite el GRU principal y Productos principal. Cada casilla valida la estructura del archivo. Los sufijos de descarga carecen de significado. Si dos descargas tienen exactamente la misma estructura, el administrador debe seleccionar la pareja principal. No se han habilitado fuentes especializadas. Para jornada docente en el futuro se podrá invocar el mismo lector con otro par y un contexto de origen independiente.

La vista previa se ejecuta también por consola desde la carpeta del proyecto.

```bash
env -u DATABASE_URL venv/bin/python scripts/update_from_excel.py /ruta/GRU.xlsx --productos /ruta/Productos.xlsx --dry-run
```

La vista previa revierte los cambios del lote y devuelve el resumen del catálogo que quedaría. Al confirmar, SQLite exporta el JSON de respaldo y el CSV temático. Los procesos locales de preparación y carga inicial emplean el mismo lector y los mismos criterios.

```bash
# Exportar el maestro de revisión sin escribir proyectos
venv/bin/python scripts/limpieza.py --gru /ruta/GRU.xlsx --productos /ruta/Productos.xlsx
# Aplicar la carga inicial en SQLite y exportar el maestro
env -u DATABASE_URL venv/bin/python scripts/build_database.py --gru /ruta/GRU.xlsx --productos /ruta/Productos.xlsx
```

Sin rutas explícitas se usan las extracciones de data/raw/main.xlsx y data/raw/productos.xlsx. El maestro es una salida de revisión. La carga lee directamente los originales para conservar las asociaciones y filas de origen.

1. Se normalizan encabezados y HERMES. GRU aporta grupos y tiene prioridad para los campos generales. Productos completa huecos y conserva el conjunto de atributos de cada producto en el registro de la fuente. Las listas de la interfaz mantienen los productos históricos.
2. Se exige título, fecha de propuesta válida desde 2016, resumen y objetivo. Los descartes se contabilizan por primera causa. La modalidad desconocida no impide un alta.
3. Solo el código HERMES normalizado identifica al proyecto. Las filas de un mismo código se consolidan y el registro se actualiza aunque cambie el título. Códigos distintos se procesan de forma independiente incluso si comparten título, QUIPU u otros atributos. Los registros ausentes permanecen. Cada proyecto tiene una fuente activa por rol principal. El nombre del archivo se conserva como procedencia. Las versiones sustituidas pasan a project_source_history y las fuentes especializadas históricas permanecen intactas.
4. El resumen de modalidad y regalías cuenta los proyectos únicos del catálogo resultante, incluidas las correcciones y los proyectos ausentes de la carga.

## Clasificación institucional

El módulo backend/institutional.py aplica las reglas al importar o consultar. El catálogo de 157 nombres se usa únicamente para evaluar resultados. La clasificación temática TF-IDF sigue su propio proceso.

- Se normalizan los cinco campos para comparar palabras sin distinción de mayúsculas, tildes, espacios o puntuación. Las fuentes conservan los originales. Las fichas anteriores a la primera carga completa pueden mostrar solo los campos históricos disponibles.
- Primero se buscan etiquetas explícitas en CONVOCATORIA y MODALIDAD. Jornada docente y externa prevalecen sobre un TIPO interno genérico. Etiquetas incompatibles dejan el caso pendiente.
- Se busca coorganización de la UNAL con otra entidad, después indicios del organizador. Se descartan alusiones a patrocinio, colaboración o beneficiarios. Una mención aislada de Colciencias o Minciencias es insuficiente. Contrapartidas sin origen claro se envía a revisión.
- Registro único explícito prevalece sobre un tipo interno genérico. En ausencia de evidencia específica se admite una etiqueta interna o externa expresa en los campos de tipo. Nacional, sede y facultad por sí solos son insuficientes. Las contradicciones sin resolver quedan como No determinada.
- Solo TIPO y TIPO PROYECTO aportan la evidencia de regalías. Una afirmación explícita da Sí, una negación explícita da No. La ausencia o contradicción de evidencia deja No determinada.
- Se conservan por separado la decisión automática, el motivo y la corrección. El administrador puede editar modalidad y regalías desde la ficha o elegir Usar regla automática para levantar la corrección. Cada cambio queda en project_edit_history.

## Correcciones de catálogo

Desde el detalle de un proyecto, el administrador puede editar los grupos y validar o cambiar las categorías de protección. El catálogo conserva estas correcciones en las siguientes importaciones y guarda el historial de edición. Los alias existentes se mantienen al volver a importar. La edición se abre con el botón Editar.

## Sistema de categorías

Las categorías y subcategorías se encuentran en:

```text
data/dashboard/categorias.json
```

Macrocategorías disponibles:

| ID | Macrocategoría |
|----|----------------|
| M01 | Energía Sostenible y Transición Energética |
| M02 | Ingeniería de Sistemas Inteligentes y Digitalización |
| M03 | Gestión Integral del Agua y Recursos Ambientales |
| M04 | Nuevos Materiales y Manufactura Avanzada |
| M05 | Materiales Avanzados y Nanotecnología para la Salud |
| M06 | Bioeconomía y Tecnologías Agroindustriales |
| M07 | Infraestructura Sostenible y Territorios Resilientes |
| M08 | Tecnologías para la Salud y Bioinformática |
| M09 | Economía Circular y Eco-diseño |
| M10 | Inclusión Social y Calidad de Vida |

## Funcionalidades

- Dashboard web con vista de tarjetas y tabla.
- Búsqueda por nombre, objetivo y palabras clave.
- Filtros por departamento, grupo de investigación, macrocategoría, subcategoría, año, estado y protección.
- Modal con detalle de cada proyecto.
- Edición manual de clasificación desde el detalle del proyecto.
- Importación de reportes Excel desde la interfaz con vista previa.
- Backend FastAPI con lectura y escritura en SQLite o PostgreSQL.
- Clasificación automática de proyectos con modelo local cuando está disponible.

## Notas técnicas

- En local se usa SQLite para facilitar el desarrollo.
- En Railway se usa PostgreSQL mediante la variable `DATABASE_URL`.
- El frontend intenta usar `/api/projects` y `/api/categories`. Si la API no está disponible, usa los JSON locales como respaldo.
- El archivo `data/processed/ml_dataset.csv` contiene el texto consolidado que puede alimentar el modelo de clasificación.
- La importación compara productos y palabras clave sin depender del orden en que los devuelva la base de datos.

## Estado del proyecto

Versión funcional con dashboard, API, importación de Excel, base local y despliegue en Railway. Las operaciones de edición requieren una sesión administrativa.

## Información financiera según el estado

La fecha de propuesta desde 2016, el título, el resumen y el objetivo determinan la inclusión. Se mantienen los reportes GRU y Productos. La financiación no condiciona el ingreso. La normalización distingue Finalizado de Por finalizar entidad externa. Los catálogos anteriores requieren actualizar los datos desde los reportes principales para recuperar los estados exactos y la fecha de cambio a Finalizado.

El módulo backend/finance.py conserva los ocho conceptos originales. Para finalizados, el indicador público es la ejecución disponible. El presupuesto registrado suma únicamente importes internos y externos disponibles en COP para Aprobado, Aprobado por OCAD, En legalización, En ejecución, Suspendido y Por finalizar entidad externa. Los demás estados quedan fuera de ambos indicadores sin perder sus datos originales. La lista se configura en BUDGET_STATES. El cero es válido. En la ficha solo aparece una línea de total si hay dos importes. Los totales se calculan por HERMES después de filtrar. El año de la gráfica corresponde al año del catálogo y no al año contable. La financiación registrada no implica aprobación o desembolso.

El administrador recibe la lista de finalizados sin ejecución al iniciar sesión y la puede abrir en Revisar ejecución. Se priorizan quienes tienen financiación, luego la fecha más antigua. Posponer conserva el pendiente. Revisado sin información guarda el estado de los importes en project_edits. Un cambio relevante reactiva la revisión. El valor manual tiene prioridad sobre GRU, Productos y los valores conservados. Borrar la corrección en la ficha recupera el dato de HERMES. Las diferencias se notifican en la importación. Los eventos se conservan en project_edit_history.

Los importes se procesan con aritmética decimal. Para textos ambiguos, un único separador seguido de tres cifras con uno a tres dígitos a la izquierda se interpreta como separación de miles.
