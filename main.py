import os
from typing import Optional
from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

load_dotenv("/opt/servicedesk/.env")

app = FastAPI(title="Service Desk API", version="1.0.0")

def get_db_connection():
    return psycopg2.connect(
        host=os.getenv("DB_HOST", "127.0.0.1"),
        port=os.getenv("DB_PORT", "5432"),
        dbname=os.getenv("DB_NAME", "servicedesk"),
        user=os.getenv("DB_USER", "servicedesk_user"),
        password=os.getenv("DB_PASSWORD", "ServiceDesk2026"),
        cursor_factory=RealDictCursor
    )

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
from fastapi.staticfiles import StaticFiles
app.mount("/", StaticFiles(directory="/opt/servicedesk/web", html=True), name="web")
