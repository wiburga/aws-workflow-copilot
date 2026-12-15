# Enfoque — Reto 5: Productividad laboral

Aplicación web en Flask para convertir notas de trabajo en un resumen ejecutivo, un checklist priorizado y reportes consultables. La interfaz está en español y utiliza un tema oscuro adaptable a móvil.

El análisis usa Amazon Bedrock para generar un título, resumen ejecutivo, acuerdos y tareas estructuradas. Si Bedrock no está disponible, falla o no tiene permisos, la aplicación recurre automáticamente al analizador local por reglas. Los reportes se pueden guardar en modo local para desarrollo o en Amazon DynamoDB o Amazon S3 con `boto3`.

## Requisitos

- Python 3.10 o posterior
- pip
- Para almacenamiento AWS: una cuenta/configuración de AWS con permisos para el servicio elegido
- Opcional: permisos de Amazon Bedrock para usar el análisis con IA; sin ellos se usa el fallback local

## Instalación y ejecución local

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python app.py
```

Abre [http://127.0.0.1:5000](http://127.0.0.1:5000). El modo `local` guarda los reportes como JSON bajo `instance/reports/`; no requiere credenciales AWS.

## Almacenamiento en DynamoDB

1. Crea una tabla en la región indicada por `AWS_REGION`, con clave de partición `id` de tipo **String**. No se requiere clave de ordenación.
2. Edita `.env`:

   ```dotenv
   STORAGE_BACKEND=dynamodb
   AWS_REGION=us-east-1
   DYNAMODB_TABLE=productividad-reportes
   ```

3. Configura las credenciales mediante un perfil de AWS CLI, variables estándar de AWS o un rol de IAM. No agregues claves al código ni al archivo `.env.example`.
4. Concede a la identidad de la aplicación permisos para `dynamodb:PutItem`, `dynamodb:GetItem` y `dynamodb:Scan` sobre la tabla.

La tabla debe existir antes de ejecutar la aplicación. La consulta de reportes usa `Scan`, apropiado para la demostración del reto; para volúmenes grandes, se recomienda un índice/consulta ordenada por fecha.

## Almacenamiento en Amazon S3

Selecciona S3 en `.env` y especifica un bucket existente:

```dotenv
STORAGE_BACKEND=s3
AWS_REGION=us-east-1
S3_BUCKET=mi-bucket-de-reportes
S3_PREFIX=reportes
```

Configura la identidad de AWS fuera del repositorio y concede `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` y `s3:ListBucket` para el bucket/prefijo correspondiente. Cada reporte se almacena como un objeto JSON; la pantalla muestra los 50 más recientes. Se recomienda habilitar cifrado y políticas de ciclo de vida en el bucket de acuerdo con las necesidades del proyecto.

Bedrock se configura de forma independiente del almacenamiento:

```dotenv
BEDROCK_MODEL_ID=us.amazon.nova-lite-v1:0
BEDROCK_REGION=us-east-1
```

La identidad de AWS necesita `bedrock:InvokeModel` para el modelo en la región indicada. Un error de permisos o de invocación se registra en el log y activa el analizador local; no impide guardar el reporte.

## Uso

1. Pega notas en el área de texto o selecciona **Cargar ejemplo**.
2. Haz clic en **Generar mi reporte**.
3. Consulta el resumen, acuerdos, prioridades y checklist.
4. Selecciona un reporte reciente para volver a consultarlo. El estado de cada casilla se guarda en el almacenamiento configurado.

## API

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `/` | Interfaz web |
| `GET` | `/api/sample` | Notas de ejemplo |
| `POST` | `/api/reports` | Analiza y guarda notas; JSON: `{"notes": "..."}` |
| `GET` | `/api/reports` | Lista hasta 50 reportes recientes |
| `GET` | `/api/reports/<id>` | Consulta un reporte guardado |
| `PATCH` | `/api/reportes/<id>` | Actualiza una tarea; JSON: `{"indice_tarea": 0, "completada": true}` |
| `DELETE` | `/api/reportes/<id>` | Elimina el reporte del almacenamiento configurado |

El endpoint de creación devuelve el reporte en JSON con `id`, `created_at`, `source_notes`, `titulo`, `resumen_ejecutivo`, `acuerdos_clave`, `tareas` y `motor_ia`. Cada tarea incluye `texto`, `prioridad`, `responsable` y `completada`. Las notas están limitadas a 64 KB.

## Estructura

```text
.
├── app.py
├── requirements.txt
├── .env.example
├── sample-data/
│   └── ejemplo.txt
└── templates/
    └── index.html
```

## Seguridad y despliegue

- No hay credenciales en el repositorio. Usa roles IAM o perfiles/variables de entorno protegidos.
- ## Despliegue en Producción y Arquitectura en AWS

**Enfoque** está desplegado en **Amazon Web Services (AWS)** mediante contenedores gestionados y almacenamiento persistente en la nube:

- **URL Pública (Producción):** [https://en-d28ce007e9c241efa46d3228e8274b28.ecs.us-east-2.on.aws](https://en-d28ce007e9c241efa46d3228e8274b28.ecs.us-east-2.on.aws)
- **Registro de Contenedores (Amazon ECR):** Imagen Docker construida con Python, Flask y Gunicorn (`enfoque-hackathon:latest`) alojada en `us-east-2`.
- **Orquestación y Cómputo (Amazon ECS):** Servicio exprés `enfoque-hackathon-fea2` ejecutándose en el clúster `default` (`us-east-2`) exponiendo el puerto `8080` con enrutamiento HTTPS gestionado.
- **Almacenamiento Persistente (Amazon S3):** Bucket `enfoque-hackathon-wiburga-2026` donde cada reporte ejecutivo se serializa y persiste como archivo `.json` bajo el prefijo `reportes/`.
- **Seguridad y Permisos (AWS IAM):** Usuario de aplicación dedicado (`enfoque-app-user`) con políticas de acceso restringidas exclusivamente a las operaciones de lectura y escritura sobre el bucket del proyecto.

### Flujo de Datos en la Nube

1. El usuario ingresa notas de trabajo o minutas sin estructurar desde la interfaz web pública alojada en **Amazon ECS**.
2. El backend en **Flask + Gunicorn** procesa el texto, genera el resumen ejecutivo y clasifica las tareas por prioridad.
3. A través de `boto3`, la aplicación guarda el reporte estructurado en **Amazon S3** (`s3://enfoque-hackathon-wiburga-2026/reportes/`) y recupera el historial reciente en cada carga de sesión.
- `.env` está excluido por Git; conserva `.env.example` sin secretos.
- Las notas de trabajo pueden contener información sensible. Elige almacenamiento y retención conforme a las políticas de tu organización.
- `FLASK_DEBUG` debe permanecer en `false` fuera del desarrollo local. Para producción, usa un servidor WSGI (por ejemplo, Gunicorn) detrás de un proxy HTTPS y configura autenticación si la aplicación será compartida.
- El modo local está pensado para desarrollo de una sola instancia, no como almacenamiento de producción.
## Flujo de Desarrollo Asistido por IA (GitHub Copilot)

El desarrollo, la refactorización de interfaz y las validaciones de **Enfoque** se aceleraron mediante **GitHub Copilot** en flujo iterativo por contratos:

- **Integración de Amazon Bedrock con respaldo automático (`app.py`):** Generación de la capa de inferencia sobre `bedrock-runtime` (`us.amazon.nova-lite-v1:0`), manteniendo compatibilidad con el analizador local como *fallback* automático y el contrato `PATCH /api/reportes/<reporte_id>` para actualizar tareas en **Amazon S3**.
- **Interfaz reactiva y copiloto SVG (`templates/index.html`):** Implementación de la identidad visual oscura, badges de prioridad, barra de progreso persistente, plantillas rápidas, exportación a Markdown y estados animados en SVG/CSS (`idle`, `thinking`, `success`) sin dependencias externas.
- **Pruebas y validación responsiva:** Verificación de contratos JSON (`POST /api/reports` y `PATCH`), pruebas de estados de error/acceso denegado y validación visual en escritorio y móvil (`390 px`) antes del despliegue en **Amazon ECS**.