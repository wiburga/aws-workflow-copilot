import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template, request

load_dotenv()

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024

SAMPLE_PATH = Path(__file__).parent / "sample-data" / "ejemplo.txt"
ACTION_PATTERN = re.compile(
    r"\b("
    r"definir|preparar|prepara|enviar|envia|revisar|revisa|crear|crea|"
    r"actualizar|actualiza|contactar|contacta|coordinar|coordina|"
    r"implementar|implementa|implemente|validar|valida|confirmar|confirma|"
    r"agendar|agenda|entregar|entrega|documentar|documenta|resolver|resuelve|"
    r"analizar|analiza|presentar|presenta|completar|completa|"
    r"follow up|send|review|prepare|schedule|update|create|deliver|"
    r"confirm|check|finish|share|call|meet|"
    r"pendiente|pendientes|acordamos|acordado|debo|debe|hay que|"
    r"necesitamos|necesito|responsable|prods?|reu|pagos?|pasarela|"
    r"ssl|dominio|lanz\w*|"
    r"payment|payments|gateway|domain|launch\w*"
    r")\b",
    re.IGNORECASE,
)
HIGH_PRIORITY_PATTERN = re.compile(
    r"\b(urgente|urgencia|hoy|inmediato|inmediatamente|bloqueante|"
    r"critico|cr[ií]tico|asap|antes de|vencid[oa]|prioridad alta|"
    r"ojo|riesgo|ca[ií]do|incidente cr[ií]tico)\b",
    re.IGNORECASE,
)
MEDIUM_PRIORITY_PATTERN = re.compile(
    r"\b(esta semana|pr[oó]ximo|manana|mañana|deadline|fecha l[ií]mite|"
    r"importante|prioridad media)\b",
    re.IGNORECASE,
)
AGREEMENT_PATTERN = re.compile(
    r"\b(acord\w*|acuerdo|decid\w*|queda definido|se confirma|agreed|"
    r"decision|decided|aprob\w*)\b|"
    r"\bsi\b.{0,120}\b(entonces|lanzamos|publicamos|liberamos|avanzamos|"
    r"se aprueba|queda listo)\b|"
    r"¿[^?\n]*(podemos|confirmamos|aprobamos|lanzamos|publicamos|"
    r"cerramos|dejamos|quedamos)[^?\n]*\?",
    re.IGNORECASE,
)
CRITICAL_TOPIC_PATTERN = re.compile(
    r"\b(pagos?|pasarela|ssl|certificados?|dominio|lanz\w*|"
    r"payments?|gateway|domain|launch\w*)\b",
    re.IGNORECASE,
)
PAYMENT_TOPIC_PATTERN = re.compile(
    r"\b(pagos?|pasarela|payments?|gateway)\b", re.IGNORECASE
)
RELEASE_TOPIC_PATTERN = re.compile(
    r"\b(ssl|certificados?|dominio|lanz\w*|domain|launch\w*)\b", re.IGNORECASE
)
MARKER_ONLY_PATTERN = re.compile(r"^(?:o[jh]o[!:.,\s]*|urgente[!:.,\s]*)$", re.IGNORECASE)
RESPONSIBLE_ALIASES = (
    ("Dani", re.compile(r"\b(?:dani|daniel|daniela)\b", re.IGNORECASE)),
    ("Marcos", re.compile(r"\bmarcos\b", re.IGNORECASE)),
    ("María", re.compile(r"\bmar[ií]a\b", re.IGNORECASE)),
    ("Ana", re.compile(r"\bana\b", re.IGNORECASE)),
    ("Luis", re.compile(r"\bluis\b", re.IGNORECASE)),
    ("Diego", re.compile(r"\bdiego\b", re.IGNORECASE)),
    ("Lucía", re.compile(r"\bluc[ií]a\b", re.IGNORECASE)),
    ("Carlos", re.compile(r"\bcarlos\b", re.IGNORECASE)),
    ("Laura", re.compile(r"\blaura\b", re.IGNORECASE)),
    ("Atención al cliente", re.compile(r"\batenci[oó]n\s+al\s+cliente\b", re.IGNORECASE)),
    ("Logística", re.compile(r"\blog[ií]stica\b", re.IGNORECASE)),
    ("Diseño", re.compile(r"\bdise[nñ]o\b", re.IGNORECASE)),
    ("Producto", re.compile(r"\b(?:prods?|productos?|product\s+owner)\b", re.IGNORECASE)),
    ("Desarrollo", re.compile(r"\b(?:desarrollo|devs?)\b", re.IGNORECASE)),
    ("Soporte", re.compile(r"\bsoporte\b", re.IGNORECASE)),
    ("Marketing", re.compile(r"\bmarketing\b", re.IGNORECASE)),
    ("QA", re.compile(r"\bqa\b", re.IGNORECASE)),
    ("Ventas", re.compile(r"\bventas?\b", re.IGNORECASE)),
)
GENERIC_RESPONSIBLE_PATTERN = re.compile(
    r"^\s*([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{2,})"
    r"(?=\s*(?::|[-–—])|\s+(?:con|revis\w*|valid\w*|coord\w*|"
    r"confirm\w*|prepar\w*|resolver|lleva|ve)\b)"
)


def _note_items(notes):
    items = []
    pending_markers = []
    for line in notes.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line)
        item = re.sub(r"\s+", " ", cleaned).strip(" \t:-")
        if not item:
            continue
        if MARKER_ONLY_PATTERN.fullmatch(item):
            if items:
                items[-1] = f"{item} {items[-1]}"
            else:
                pending_markers.append(item)
            continue
        if pending_markers:
            item = " ".join(pending_markers + [item])
            pending_markers.clear()
        items.append(item)
    items.extend(pending_markers)
    return items


def _responsible_in_text(text):
    for name, pattern in RESPONSIBLE_ALIASES:
        if pattern.search(text):
            return name
    match = GENERIC_RESPONSIBLE_PATTERN.search(text)
    return match.group(1).strip() if match else None


def _infer_responsible(text, notes=None):
    responsible = _responsible_in_text(text)
    if responsible:
        return responsible
    topic = _task_topic(text)
    if topic and notes:
        for item in _note_items(notes):
            if _task_topic(item) == topic:
                responsible = _responsible_in_text(item)
                if responsible:
                    return responsible
    return "Sin asignar"


def _task_topic(text):
    if PAYMENT_TOPIC_PATTERN.search(text):
        return "payments"
    if RELEASE_TOPIC_PATTERN.search(text):
        return "release"
    return None


def _merge_related_tasks(tasks):
    merged = []
    positions = {}
    priority_rank = {"Baja": 0, "Media": 1, "Alta": 2}
    for task in tasks:
        owner = task["responsable"].strip().casefold()
        topic = _task_topic(task["texto"])
        if owner and owner != "sin asignar" and topic:
            key = ("owner-topic", owner, topic)
        else:
            normalized_text = re.sub(r"\W+", " ", task["texto"].casefold()).strip()
            key = ("text", owner, normalized_text)
        if key not in positions:
            positions[key] = len(merged)
            merged.append(task.copy())
            continue
        existing = merged[positions[key]]
        if task["texto"].casefold() not in existing["texto"].casefold():
            existing["texto"] = f"{existing['texto']} / {task['texto']}"
        if priority_rank[task["prioridad"]] > priority_rank[existing["prioridad"]]:
            existing["prioridad"] = task["prioridad"]
    return merged


def _priority_for_task(text):
    if HIGH_PRIORITY_PATTERN.search(text) or CRITICAL_TOPIC_PATTERN.search(text):
        return "Alta"
    if MEDIUM_PRIORITY_PATTERN.search(text):
        return "Media"
    if ACTION_PATTERN.search(text):
        return "Baja"
    return "Baja"


def _analyze_notes_fallback(notes):
    """Keep every meaningful note line while building a prioritized checklist."""
    items = [
        item
        for item in _note_items(notes)
        if not MARKER_ONLY_PATTERN.fullmatch(item)
    ]
    if not items:
        raise ValueError("Agrega notas con al menos una idea para generar el reporte.")

    summary_parts = items[:2]
    summary = ". ".join(part[0].upper() + part[1:] for part in summary_parts)
    if len(summary) > 360:
        summary = summary[:357].rsplit(" ", 1)[0] + "..."

    candidates = []
    for item in items:
        candidates.append(
            {
                "texto": item,
                "prioridad": _priority_for_task(item),
                "responsable": _infer_responsible(item, notes),
                "completada": False,
            }
        )

    candidates = _merge_related_tasks(candidates)
    candidates.sort(
        key=lambda task: {"Alta": 0, "Media": 1, "Baja": 2}[task["prioridad"]]
    )
    agreements = [item for item in items if AGREEMENT_PATTERN.search(item)]
    return {
        "titulo": items[0][:80],
        "resumen_ejecutivo": summary,
        "acuerdos_clave": agreements,
        "tareas": candidates,
        "motor_ia": "fallback",
    }


def _bedrock_analysis(notes):
    model_id = os.getenv("BEDROCK_MODEL_ID", "us.amazon.nova-lite-v1:0")
    region = os.getenv("BEDROCK_REGION", "us-east-1")
    prompt = (
        "Analiza las siguientes notas de trabajo en español y devuelve solamente "
        "un objeto JSON válido con estas claves: titulo (string), "
        "resumen_ejecutivo (string), acuerdos_clave (lista de strings), "
        "tareas (lista de objetos con texto, prioridad que sea Alta, Media o Baja, "
        "responsable como string y completada como false). No agregues otras claves. "
        "Las notas pueden ser informales, abreviadas y telegráficas: interpreta "
        "'prods' como productos/área de producto y 'reu' como reunión cuando el "
        "contexto lo indique; 'OJO!!!' señala una alerta y posible urgencia. "
        "No descartes información por estar abreviada. Extrae acuerdos incluso si "
        "aparecen como preguntas o condiciones, por ejemplo '¿lanzamos si ...?' o "
        "'si ..., entonces ...'. Infiere responsables por contexto y conserva el "
        "nombre o equipo más específico que aparezca: Dani, Marcos, Diseño, "
        "Logística, Atención al cliente, Producto, etc. Si la misma persona aparece "
        "varias veces en una misma responsabilidad, combina esas menciones en una "
        "sola tarea (por ejemplo, Dani con pagos y pasarela); no dupliques la tarea "
        "ni al responsable. Clasifica siempre como Alta los temas críticos de pagos, "
        "pasarela/gateway, SSL/certificados, dominio o lanzamiento, aunque no estén "
        "marcados como urgentes. OJO!!!, bloqueos y riesgos también elevan prioridad. "
        "Usa Media para compromisos próximos/importantes y Baja para el resto. "
        "No inventes acuerdos ni responsables; usa 'Sin asignar' cuando no puedas "
        "inferirlos. Limita las tareas a 8 y establece completada en false.\n\n"
        f"Notas:\n{notes}"
    )
    client = boto3.client("bedrock-runtime", region_name=region)
    response = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={"maxTokens": 1200, "temperature": 0.2},
    )
    content = response["output"]["message"]["content"]
    response_text = "".join(
        part["text"]
        for part in content
        if isinstance(part, dict) and isinstance(part.get("text"), str)
    ).strip()
    if not response_text:
        raise ValueError(
            "Bedrock devolvió una respuesta vacía; no hay texto JSON para procesar."
        )

    fenced_json = re.search(
        r"```(?:\s*json)?\s*(.*?)\s*```",
        response_text,
        re.IGNORECASE | re.DOTALL,
    )
    if fenced_json:
        response_text = fenced_json.group(1).strip()
    else:
        response_text = re.sub(
            r"```(?:json)?", "", response_text, flags=re.IGNORECASE
        ).strip()

    json_start = response_text.find("{")
    json_end = response_text.rfind("}")
    if json_start == -1 or json_end < json_start:
        raise ValueError("La respuesta de Bedrock no contiene un objeto JSON.")
    data = json.loads(response_text[json_start : json_end + 1])
    if not isinstance(data, dict):
        raise ValueError("La respuesta de Bedrock no es un objeto JSON.")

    title = data.get("titulo")
    summary = data.get("resumen_ejecutivo")
    agreements = data.get("acuerdos_clave")
    tasks = data.get("tareas")
    if (
        not isinstance(title, str)
        or not title.strip()
        or not isinstance(summary, str)
        or not summary.strip()
        or not isinstance(agreements, list)
        or not all(isinstance(item, str) for item in agreements)
        or not isinstance(tasks, list)
    ):
        raise ValueError("La respuesta de Bedrock no cumple el esquema esperado.")

    normalized_tasks = []
    for task in tasks[:8]:
        if not isinstance(task, dict):
            raise ValueError("Bedrock devolvió una tarea con formato inválido.")
        text = task.get("texto")
        priority = task.get("prioridad")
        responsible = task.get("responsable", "Sin asignar")
        if (
            not isinstance(text, str)
            or not text.strip()
            or priority not in ("Alta", "Media", "Baja")
            or not isinstance(responsible, str)
        ):
            raise ValueError("Bedrock devolvió una tarea con formato inválido.")
        if HIGH_PRIORITY_PATTERN.search(text) or CRITICAL_TOPIC_PATTERN.search(text):
            priority = "Alta"
        if not responsible.strip() or responsible.strip().casefold() == "sin asignar":
            responsible = _infer_responsible(text, notes)
        normalized_tasks.append(
            {
                "texto": text.strip(),
                "prioridad": priority,
                "responsable": responsible.strip() or "Sin asignar",
                "completada": False,
            }
        )

    normalized_tasks = _merge_related_tasks(normalized_tasks)
    return {
        "titulo": title.strip(),
        "resumen_ejecutivo": summary.strip(),
        "acuerdos_clave": list(dict.fromkeys(item.strip() for item in agreements)),
        "tareas": normalized_tasks,
        "motor_ia": "bedrock",
    }


def analyze_notes(notes):
    try:
        return _bedrock_analysis(notes)
    except Exception as error:
        app.logger.warning(
            "Bedrock no pudo analizar las notas; se usará fallback: %s", error
        )
        return _analyze_notes_fallback(notes)


def _local_reports_dir():
    return Path(app.instance_path) / "reports"


def save_report(report):
    backend = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    if backend == "local":
        reports_dir = _local_reports_dir()
        reports_dir.mkdir(parents=True, exist_ok=True)
        (reports_dir / (report["id"] + ".json")).write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return

    region = os.getenv("AWS_REGION", "us-east-1")
    if backend == "dynamodb":
        table_name = os.getenv("DYNAMODB_TABLE")
        if not table_name:
            raise RuntimeError("Configura DYNAMODB_TABLE para usar DynamoDB.")
        boto3.resource("dynamodb", region_name=region).Table(table_name).put_item(
            Item=report
        )
        return
    if backend == "s3":
        bucket = os.getenv("S3_BUCKET")
        if not bucket:
            raise RuntimeError("Configura S3_BUCKET para usar Amazon S3.")
        prefix = os.getenv("S3_PREFIX", "reportes").strip("/")
        key = f"{prefix}/{report['id']}.json" if prefix else f"{report['id']}.json"
        boto3.client("s3", region_name=region).put_object(
            Bucket=bucket,
            Key=key,
            Body=json.dumps(report, ensure_ascii=False).encode("utf-8"),
            ContentType="application/json; charset=utf-8",
        )
        return
    raise RuntimeError("STORAGE_BACKEND debe ser local, dynamodb o s3.")


def list_reports():
    backend = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    if backend == "local":
        reports = []
        for path in _local_reports_dir().glob("*.json"):
            reports.append(json.loads(path.read_text(encoding="utf-8")))
        return sorted(reports, key=lambda report: report["created_at"], reverse=True)[:50]

    region = os.getenv("AWS_REGION", "us-east-1")
    if backend == "dynamodb":
        table_name = os.getenv("DYNAMODB_TABLE")
        if not table_name:
            raise RuntimeError("Configura DYNAMODB_TABLE para usar DynamoDB.")
        table = boto3.resource("dynamodb", region_name=region).Table(table_name)
        reports = []
        response = table.scan()
        reports.extend(response.get("Items", []))
        while response.get("LastEvaluatedKey") and len(reports) < 500:
            response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
            reports.extend(response.get("Items", []))
        return sorted(reports, key=lambda report: report["created_at"], reverse=True)[:50]
    if backend == "s3":
        bucket = os.getenv("S3_BUCKET")
        if not bucket:
            raise RuntimeError("Configura S3_BUCKET para usar Amazon S3.")
        prefix = os.getenv("S3_PREFIX", "reportes").strip("/")
        listing_prefix = f"{prefix}/" if prefix else ""
        client = boto3.client("s3", region_name=region)
        objects = []
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=listing_prefix):
            objects.extend(page.get("Contents", []))
        objects.sort(key=lambda item: item["LastModified"], reverse=True)
        reports = []
        for item in objects[:50]:
            response = client.get_object(Bucket=bucket, Key=item["Key"])
            reports.append(json.loads(response["Body"].read().decode("utf-8")))
        return reports
    raise RuntimeError("STORAGE_BACKEND debe ser local, dynamodb o s3.")


def get_report(report_id):
    try:
        report_id = str(uuid.UUID(report_id))
    except ValueError:
        return None

    backend = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    if backend == "local":
        path = _local_reports_dir() / (report_id + ".json")
        if not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    region = os.getenv("AWS_REGION", "us-east-1")
    if backend == "dynamodb":
        table_name = os.getenv("DYNAMODB_TABLE")
        if not table_name:
            raise RuntimeError("Configura DYNAMODB_TABLE para usar DynamoDB.")
        response = boto3.resource("dynamodb", region_name=region).Table(table_name).get_item(
            Key={"id": report_id}
        )
        return response.get("Item")
    if backend == "s3":
        bucket = os.getenv("S3_BUCKET")
        if not bucket:
            raise RuntimeError("Configura S3_BUCKET para usar Amazon S3.")
        prefix = os.getenv("S3_PREFIX", "reportes").strip("/")
        key = f"{prefix}/{report_id}.json" if prefix else f"{report_id}.json"
        try:
            response = boto3.client("s3", region_name=region).get_object(
                Bucket=bucket, Key=key
            )
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return None
            raise
        return json.loads(response["Body"].read().decode("utf-8"))
    raise RuntimeError("STORAGE_BACKEND debe ser local, dynamodb o s3.")


def delete_report(report_id):
    try:
        report_id = str(uuid.UUID(report_id))
    except ValueError:
        return False

    backend = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    if backend == "local":
        path = _local_reports_dir() / (report_id + ".json")
        if not path.is_file():
            return False
        path.unlink()
        return True

    region = os.getenv("AWS_REGION", "us-east-1")
    if backend == "dynamodb":
        table_name = os.getenv("DYNAMODB_TABLE")
        if not table_name:
            raise RuntimeError("Configura DYNAMODB_TABLE para usar DynamoDB.")
        response = boto3.resource("dynamodb", region_name=region).Table(
            table_name
        ).delete_item(Key={"id": report_id}, ReturnValues="ALL_OLD")
        return bool(response.get("Attributes"))
    if backend == "s3":
        bucket = os.getenv("S3_BUCKET")
        if not bucket:
            raise RuntimeError("Configura S3_BUCKET para usar Amazon S3.")
        prefix = os.getenv("S3_PREFIX", "reportes").strip("/")
        key = f"{prefix}/{report_id}.json" if prefix else f"{report_id}.json"
        boto3.client("s3", region_name=region).delete_object(Bucket=bucket, Key=key)
        return True
    raise RuntimeError("STORAGE_BACKEND debe ser local, dynamodb o s3.")


def _storage_error(error):
    app.logger.exception("No fue posible acceder al almacenamiento de reportes.")
    if isinstance(error, RuntimeError):
        message = str(error)
        status = 400
    elif isinstance(error, (BotoCoreError, ClientError)):
        message = "No se pudo acceder a AWS. Revisa la región, los permisos y la configuración."
        status = 503
    else:
        message = "No se pudo leer o guardar el reporte. Revisa los permisos de almacenamiento."
        status = 500
    return jsonify({"error": message}), status


@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/sample")
def sample():
    return jsonify({"notes": SAMPLE_PATH.read_text(encoding="utf-8")})


@app.post("/api/reports")
def create_report():
    payload = request.get_json(silent=True) or {}
    notes = payload.get("notes", "")
    if not isinstance(notes, str) or not notes.strip():
        return jsonify({"error": "Escribe o carga notas antes de generar el reporte."}), 400
    try:
        result = analyze_notes(notes.strip())
    except ValueError as error:
        return jsonify({"error": str(error)}), 400

    report = {
        "id": str(uuid.uuid4()),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_notes": notes.strip(),
        **result,
    }
    try:
        save_report(report)
    except (RuntimeError, BotoCoreError, ClientError, OSError) as error:
        return _storage_error(error)
    return jsonify(report), 201


@app.get("/api/reports")
def reports():
    try:
        return jsonify({"reports": list_reports()})
    except (RuntimeError, BotoCoreError, ClientError, OSError, ValueError) as error:
        return _storage_error(error)


@app.get("/api/reports/<report_id>")
def report_detail(report_id):
    try:
        report = get_report(report_id)
    except (RuntimeError, BotoCoreError, ClientError, OSError, ValueError) as error:
        return _storage_error(error)
    if report is None:
        return jsonify({"error": "No se encontró el reporte solicitado."}), 404
    return jsonify(report)


@app.patch("/api/reportes/<report_id>")
def update_report_task(report_id):
    payload = request.get_json(silent=True)
    if (
        not isinstance(payload, dict)
        or not isinstance(payload.get("indice_tarea"), int)
        or isinstance(payload.get("indice_tarea"), bool)
        or not isinstance(payload.get("completada"), bool)
    ):
        return jsonify(
            {"error": "Envía indice_tarea (entero) y completada (booleano)."}
        ), 400

    try:
        report = get_report(report_id)
        if report is None:
            return jsonify({"error": "No se encontró el reporte solicitado."}), 404
        task_index = payload["indice_tarea"]
        tasks = report.get("tareas")
        if not isinstance(tasks, list) or not 0 <= task_index < len(tasks):
            return jsonify({"error": "No se encontró la tarea solicitada."}), 404
        if not isinstance(tasks[task_index], dict):
            return jsonify({"error": "La tarea almacenada tiene un formato inválido."}), 500
        tasks[task_index]["completada"] = payload["completada"]
        save_report(report)
    except (RuntimeError, BotoCoreError, ClientError, OSError, ValueError) as error:
        return _storage_error(error)
    return jsonify(report)


@app.delete("/api/reportes/<report_id>")
def remove_report(report_id):
    try:
        deleted = delete_report(report_id)
    except (RuntimeError, BotoCoreError, ClientError, OSError, ValueError) as error:
        return _storage_error(error)
    if not deleted:
        return jsonify({"error": "No se encontró el reporte solicitado."}), 404
    return jsonify({"ok": True})


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify({"error": "Las notas superan el límite de 64 KB."}), 413


if __name__ == "__main__":
    app.run(
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true",
    )
