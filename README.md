# Enfoque — Reto 5: Productividad laboral

Aplicación web en Flask para convertir notas de trabajo en un resumen ejecutivo, un checklist priorizado y reportes consultables. La interfaz está en español y utiliza un tema oscuro adaptable a móvil.

El análisis funciona localmente mediante reglas sencillas: detecta frases de acción y señales de urgencia, sin enviar notas a un proveedor externo ni requerir una API de IA. Los reportes se pueden guardar en modo local para desarrollo o en Amazon DynamoDB o Amazon S3 con `boto3`.

## Requisitos

- Python 3.10 o posterior
- pip
- Para almacenamiento AWS: una cuenta/configuración de AWS con permisos para el servicio elegido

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

Configura la identidad de AWS fuera del repositorio y concede `s3:PutObject`, `s3:GetObject` y `s3:ListBucket` para el bucket/prefijo correspondiente. Cada reporte se almacena como un objeto JSON; la pantalla muestra los 50 más recientes. Se recomienda habilitar cifrado y políticas de ciclo de vida en el bucket de acuerdo con las necesidades del proyecto.

## Uso

1. Pega notas en el área de texto o selecciona **Cargar ejemplo**.
2. Haz clic en **Generar mi reporte**.
3. Consulta el resumen, prioridades y checklist; las casillas permiten marcar tareas durante la sesión.
4. Selecciona un reporte reciente para volver a consultarlo.

## API

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `/` | Interfaz web |
| `GET` | `/api/sample` | Notas de ejemplo |
| `POST` | `/api/reports` | Analiza y guarda notas; JSON: `{"notes": "..."}` |
| `GET` | `/api/reports` | Lista hasta 50 reportes recientes |
| `GET` | `/api/reports/<id>` | Consulta un reporte guardado |

El endpoint de creación devuelve el reporte en JSON con `id`, `created_at`, `summary`, `tasks`, `priorities` y `source_notes`. Las notas están limitadas a 64 KB.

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
- `.env` está excluido por Git; conserva `.env.example` sin secretos.
- Las notas de trabajo pueden contener información sensible. Elige almacenamiento y retención conforme a las políticas de tu organización.
- `FLASK_DEBUG` debe permanecer en `false` fuera del desarrollo local. Para producción, usa un servidor WSGI (por ejemplo, Gunicorn) detrás de un proxy HTTPS y configura autenticación si la aplicación será compartida.
- El modo local está pensado para desarrollo de una sola instancia, no como almacenamiento de producción.
