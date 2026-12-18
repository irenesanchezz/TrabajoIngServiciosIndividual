import os
import time
from typing import Optional
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from prometheus_client import Counter, Gauge, Histogram, generate_latest, CONTENT_TYPE_LATEST

load_dotenv("/opt/servicedesk/.env")

app = FastAPI(title="Service Desk API", version="1.0.0")

# --- Métricas de Prometheus ---
REQUEST_COUNT = Counter(
    "servicedesk_http_requests_total",
    "Total de peticiones HTTP recibidas por la API",
    ["method", "endpoint", "status"],
)
ERROR_COUNT = Counter(
    "servicedesk_http_errors_total",
    "Total de peticiones HTTP con error (4xx y 5xx)",
    ["method", "endpoint", "status"],
)
REQUEST_LATENCY = Histogram(
    "servicedesk_http_request_duration_seconds",
    "Tiempo de respuesta de las peticiones HTTP en segundos",
    ["method", "endpoint"],
)
APP_UP = Gauge(
    "servicedesk_app_up",
    "Estado de la aplicación (1 = activa)",
)
DB_UP = Gauge(
    "servicedesk_db_up",
    "Estado de la base de datos (1 = disponible, 0 = error)",
)
APP_UP.set(1)


@app.middleware("http")
async def record_metrics(request: Request, call_next):
    # No contamos las comprobaciones internas de /metrics ni /health
    if request.url.path in ("/metrics", "/health"):
        return await call_next(request)

    start_time = time.perf_counter()
    status_code = 500
    try:
        response = await call_next(request)
        status_code = response.status_code
        return response
    except Exception:
        status_code = 500
        raise
    finally:
        duration = time.perf_counter() - start_time
        route = request.scope.get("route")
        path = route.path if route else "no_encontrada"
        method = request.method
        code = str(status_code)

        REQUEST_COUNT.labels(method=method, endpoint=path, status=code).inc()
        REQUEST_LATENCY.labels(method=method, endpoint=path).observe(duration)
        if status_code >= 400:
            ERROR_COUNT.labels(method=method, endpoint=path, status=code).inc()


def get_db_connection():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "servicedesk"),
        user=os.getenv("DB_USER", "servicedesk_user"),
        password=os.getenv("DB_PASSWORD", "ServiceDesk2026"),
        cursor_factory=RealDictCursor
    )


def check_db():
    conn = None
    try:
        conn = psycopg2.connect(
            host=os.getenv("DB_HOST", "127.0.0.1"),
            port=os.getenv("DB_PORT", "5432"),
            dbname=os.getenv("DB_NAME", "servicedesk"),
            user=os.getenv("DB_USER", "servicedesk_user"),
            password=os.getenv("DB_PASSWORD", "ServiceDesk2026"),
            connect_timeout=2,
        )
        with conn.cursor() as cur:
            cur.execute("SELECT 1;")
            cur.fetchone()
        return True
    except Exception:
        return False
    finally:
        if conn is not None:
            conn.close()


# --- Modelos de datos ---
class UserCreate(BaseModel):
    name: str
    email: str

class IncidentCreate(BaseModel):
    title: str
    description: str
    priority: str = "media"
    status: str = "abierta"

class IncidentUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    priority: Optional[str] = None
    status: Optional[str] = None

class CommentCreate(BaseModel):
    user_id: int
    comment: str

# --- Endpoint de métricas (Prometheus) ---
@app.get("/metrics")
def metrics():
    DB_UP.set(1 if check_db() else 0)
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

# --- Endpoint de salud (Health Check) ---
@app.get("/health")
def health():
    db_ok = check_db()
    DB_UP.set(1 if db_ok else 0)
    if db_ok:
        return {"status": "ok", "database": "ok"}
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "error", "database": "error"},
    )

# --- Endpoints de Usuarios ---
@app.get("/api/users")
def list_users():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id, name, email FROM users ORDER BY id;")
    users = cur.fetchall()
    cur.close()
    conn.close()
    return users

@app.post("/api/users", status_code=status.HTTP_201_CREATED)
def create_user(user: UserCreate):
    conn = get_db_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "INSERT INTO users (name, email) VALUES (%s, %s) RETURNING id, name, email;",
            (user.name, user.email)
        )
        new_user = cur.fetchone()
        conn.commit()
        return new_user
    except psycopg2.IntegrityError:
        conn.rollback()
        raise HTTPException(status_code=400, detail="El email ya está registrado")
    finally:
        cur.close()
        conn.close()

# --- Endpoints de Incidencias ---
@app.get("/api/incidents")
def list_incidents():
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM incidents ORDER BY id;")
    incidents = cur.fetchall()
    cur.close()
    conn.close()
    return incidents

@app.get("/api/incidents/{incident_id}")
def get_incident(incident_id: int):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM incidents WHERE id = %s;", (incident_id,))
    incident = cur.fetchone()
    cur.close()
    conn.close()
    if not incident:
        raise HTTPException(status_code=404, detail="Incidencia no encontrada")
    return incident

@app.post("/api/incidents", status_code=status.HTTP_201_CREATED)
def create_incident(incident: IncidentCreate):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO incidents (title, description, priority, status)
        VALUES (%s, %s, %s, %s)
        RETURNING *;
        """,
        (incident.title, incident.description, incident.priority, incident.status)
    )
    new_incident = cur.fetchone()
    conn.commit()
    cur.close()
    conn.close()
    return new_incident

@app.put("/api/incidents/{incident_id}")
def update_incident(incident_id: int, incident: IncidentUpdate):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT * FROM incidents WHERE id = %s;", (incident_id,))
    existing = cur.fetchone()
    if not existing:
        cur.close()
        conn.close()
        raise HTTPException(status_code=404, detail="Incidencia no encontrada")

    title = incident.title if incident.title is not None else existing["title"]
    description = incident.description if incident.description is not None else existing["description"]
    priority = incident.priority if incident.priority is not None else existing["priority"]
    inc_status = incident.status if incident.status is not None else existing["status"]

    cur.execute(
        """
        UPDATE incidents
        SET title = %s, description = %s, priority = %s, status = %s, updated_at = CURRENT_TIMESTAMP
        WHERE id = %s
        RETURNING *;
        """,
        (title, description, priority, inc_status, incident_id)
    )
    updated = cur.fetchone()
    conn.commit()
    cur.close()
    conn.close()
    return updated

@app.delete("/api/incidents/{incident_id}")
def delete_incident(incident_id: int):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("DELETE FROM incidents WHERE id = %s RETURNING id;", (incident_id,))
    deleted = cur.fetchone()
    conn.commit()
    cur.close()
    conn.close()
    if not deleted:
        raise HTTPException(status_code=404, detail="Incidencia no encontrada")
    return {"message": f"Incidencia {incident_id} eliminada correctamente"}

# --- Endpoints de Comentarios ---
@app.get("/api/incidents/{incident_id}/comments")
def list_comments(incident_id: int):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id FROM incidents WHERE id = %s;", (incident_id,))
    if not cur.fetchone():
        cur.close()
        conn.close()
        raise HTTPException(status_code=404, detail="Incidencia no encontrada")

    cur.execute(
        """
        SELECT c.id, c.incident_id, c.user_id, u.name AS user_name, c.comment, c.created_at
        FROM comments c
        JOIN users u ON c.user_id = u.id
        WHERE c.incident_id = %s
        ORDER BY c.created_at ASC;
        """,
        (incident_id,)
    )
    comments = cur.fetchall()
    cur.close()
    conn.close()
    return comments

@app.post("/api/incidents/{incident_id}/comments", status_code=status.HTTP_201_CREATED)
def add_comment(incident_id: int, comment: CommentCreate):
    conn = get_db_connection()
    cur = conn.cursor()
    cur.execute("SELECT id FROM incidents WHERE id = %s;", (incident_id,))
    if not cur.fetchone():
        cur.close()
        conn.close()
        raise HTTPException(status_code=404, detail="Incidencia no encontrada")

    cur.execute("SELECT id FROM users WHERE id = %s;", (comment.user_id,))
    if not cur.fetchone():
        cur.close()
        conn.close()
        raise HTTPException(status_code=404, detail="Usuario no encontrado")

    cur.execute(
        """
        INSERT INTO comments (incident_id, user_id, comment)
        VALUES (%s, %s, %s)
        RETURNING *;
        """,
        (incident_id, comment.user_id, comment.comment)
    )
    new_comment = cur.fetchone()
    conn.commit()
    cur.close()
    conn.close()
    return new_comment
