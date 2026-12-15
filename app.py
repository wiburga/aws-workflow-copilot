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
    r"necesitamos|necesito|responsable"
    r")\b",
    re.IGNORECASE,
)
HIGH_PRIORITY_PATTERN = re.compile(
    r"\b(urgente|urgencia|hoy|inmediato|inmediatamente|bloqueante|"
    r"critico|cr[ií]tico|asap|antes de|vencid[oa]|prioridad alta)\b",
    re.IGNORECASE,
)
MEDIUM_PRIORITY_PATTERN = re.compile(
    r"\b(esta semana|pr[oó]ximo|manana|mañana|deadline|fecha l[ií]mite|"
    r"importante|prioridad media)\b",
    re.IGNORECASE,
)
AGREEMENT_PATTERN = re.compile(
    r"\b(acordamos|acuerdo|acuerdos|se acord[oó]|decidimos|queda definido|"
    r"se confirma|agreed|decision|decided)\b",
    re.IGNORECASE,
)


def _note_items(notes):
    cleaned = re.sub(r"(?m)^\s*(?:[-*•]|\d+[.)])\s*", "", notes)
    segments = re.split(r"[\n.!?;]+", cleaned)
    return [re.sub(r"\s+", " ", item).strip(" \t:-") for item in segments]


def _analyze_notes_fallback(notes):
    """Turn rough notes into a concise summary and an actionable checklist."""
    items = [item for item in _note_items(notes) if len(item) >= 8]
    if not items:
        raise ValueError("Agrega notas con al menos una idea para generar el reporte.")

    summary_parts = items[:2]
    summary = ". ".join(part[0].upper() + part[1:] for part in summary_parts)
    if len(summary) > 360:
        summary = summary[:357].rsplit(" ", 1)[0] + "..."

    action_items = [item for item in items if ACTION_PATTERN.search(item)]
    if not action_items:
        action_items = items[:3]

    candidates = []
    seen = set()
    for item in action_items:
        normalized = item.casefold()
        if normalized in seen:
            continue
        seen.add(normalized)
        if HIGH_PRIORITY_PATTERN.search(item):
            priority = "Alta"
        elif MEDIUM_PRIORITY_PATTERN.search(item):
            priority = "Media"
        else:
            priority = "Media" if ACTION_PATTERN.search(item) else "Baja"
        candidates.append(
            {
                "texto": item,
                "prioridad": priority,
                "responsable": "Sin asignar",
                "completada": False,
            }
        )
        if len(candidates) == 8:
            break

    candidates.sort(
        key=lambda task: {"Alta": 0, "Media": 1, "Baja": 2}[task["prioridad"]]
    )
    agreements = [item for item in items if AGREEMENT_PATTERN.search(item)][:8]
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
        "No inventes responsables ni acuerdos; usa 'Sin asignar' cuando no haya "
        "responsable explícito. Limita las tareas a 8.\n\n"
        f"Notas:\n{notes}"
    )
    client = boto3.client("bedrock-runtime", region_name=region)
    response = client.converse(
        modelId=model_id,
        messages=[{"role": "user", "content": [{"text": prompt}]}],
        inferenceConfig={"maxTokens": 1200, "temperature": 0.2},
    )
    content = response["output"]["message"]["content"]
    response_text = "".join(part.get("text", "") for part in content)
    data = json.loads(response_text)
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
        normalized_tasks.append(
            {
                "texto": text.strip(),
                "prioridad": priority,
                "responsable": responsible.strip() or "Sin asignar",
                "completada": False,
            }
        )

    return {
        "titulo": title.strip(),
        "resumen_ejecutivo": summary.strip(),
        "acuerdos_clave": agreements,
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


@app.errorhandler(413)
def request_too_large(_error):
    return jsonify({"error": "Las notas superan el límite de 64 KB."}), 413


if __name__ == "__main__":
    app.run(
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true",
    )
