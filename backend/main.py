
import json

from fastapi import FastAPI, HTTPException, Depends
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel, EmailStr, Field
from jwt import InvalidTokenError
from backend.security import decode_access_token
from backend.database import get_connection
from backend.redis_client import redis_client
from backend.security import (
    hash_password,
    verify_password,
    create_access_token
)
from psycopg.errors import UniqueViolation
app = FastAPI(title="CoreBank API")
security = HTTPBearer()

def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security)
):
    token = credentials.credentials

    try:
        payload = decode_access_token(token)
        user_id = int(payload["sub"])

    except (InvalidTokenError, KeyError, ValueError, TypeError):
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"}
        )

    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, role
                FROM users
                WHERE id = %s
                """,
                (user_id,)
            )

            user = cur.fetchone()

        if not user:
            raise HTTPException(
                status_code=401,
                detail="User not found"
            )

        return {
            "id": user[0],
            "username": user[1],
            "role": user[2]
        }

    finally:
        conn.close()

def require_role(required_role: str):

    def role_checker(
        current_user: dict = Depends(get_current_user)
    ):
        if current_user["role"] != required_role:
            raise HTTPException(
                status_code=403,
                detail="Insufficient permissions"
            )

        return current_user

    return role_checker

# Request Models

class CustomerCreate(BaseModel):
    full_name: str
    email: EmailStr


class RegisterRequest(BaseModel):
    full_name: str
    email: EmailStr
    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    username: str
    password: str

class TaskCreate(BaseModel):
    task_name: str


# General Endpoints

@app.get("/")
def home():
    return {"message": "Welcome to CoreBank Banking System"}


@app.get("/health")
def health_check():
    return {"status": "healthy"}


# Customer Endpoints

@app.get("/customers")
def get_customers():

    cached_customers = redis_client.get("corebank:customers")

    if cached_customers:
        return json.loads(cached_customers)

    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, full_name, email, created_at FROM customers ORDER BY id"
            )
            rows = cur.fetchall()

        customers = [
            {
                "id": row[0],
                "full_name": row[1],
                "email": row[2],
                "created_at": row[3].isoformat()
            }
            for row in rows
        ]

        redis_client.set(
            "corebank:customers",
            json.dumps(customers),
            ex=60
        )

        return customers

    finally:
        conn.close()


@app.post("/customers")
def create_customer(customer: CustomerCreate):

    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO customers (full_name, email)
                VALUES (%s, %s)
                RETURNING id, full_name, email, created_at
                """,
                (customer.full_name, customer.email)
            )

            row = cur.fetchone()

        conn.commit()
        redis_client.delete("corebank:customers")

        return {
            "id": row[0],
            "full_name": row[1],
            "email": row[2],
            "created_at": row[3].isoformat()
        }

    except Exception:
        conn.rollback()
        raise HTTPException(
            status_code=400,
            detail="Customer could not be created"
        )

    finally:
        conn.close()

@app.post("/auth/register", status_code=201)
def register_user(user: RegisterRequest):

    conn = get_connection()

    try:
        with conn.cursor() as cur:

            # 1. Müşteri kaydı
            cur.execute(
                """
                INSERT INTO customers (full_name, email)
                VALUES (%s, %s)
                RETURNING id
                """,
                (user.full_name, user.email)
            )

            customer_id = cur.fetchone()[0]

            # 2. Şifreyi hashleme
            hashed_password = hash_password(user.password)

            # 3. Kullanıcı hesabı oluşturma
            cur.execute(
                """
                INSERT INTO users
                (customer_id, username, password_hash)
                VALUES (%s, %s, %s)
                RETURNING id, username, role
                """,
                (customer_id, user.username, hashed_password)
            )

            new_user = cur.fetchone()

        conn.commit()

        return {
            "message": "User registered successfully",
            "user_id": new_user[0],
            "customer_id": customer_id,
            "username": new_user[1],
            "role": new_user[2]
        }

    except UniqueViolation:
        conn.rollback()
        raise HTTPException(
            status_code=409,
            detail="Email or username already exists"
        )

    except Exception:
        conn.rollback()
        raise HTTPException(
            status_code=500,
            detail="Registration failed"
        )

    finally:
        conn.close()


@app.post("/auth/login")
def login_user(user: LoginRequest):

    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, password_hash, role
                FROM users
                WHERE username = %s
                """,
                (user.username,)
            )

            db_user = cur.fetchone()

        if not db_user or not verify_password(
            user.password, db_user[2]
        ):
            raise HTTPException(
                status_code=401,
                detail="Invalid username or password",
                headers={"WWW-Authenticate": "Bearer"}
            )

        access_token = create_access_token({
            "sub": str(db_user[0]),
            "role": db_user[3]
        })

        return {
            "access_token": access_token,
            "token_type": "bearer"
        }

    finally:
        conn.close()


@app.get("/auth/me")
def get_me(current_user: dict = Depends(get_current_user)):
    return current_user
# Background Task Endpoint

@app.get("/admin/dashboard")
def admin_dashboard(
    current_user: dict = Depends(require_role("admin"))
):
    return {
        "message": "Welcome to Admin Dashboard",
        "user": current_user
    }

@app.post("/tasks")
def create_task(task: TaskCreate):

    try:
        redis_client.rpush(
            "corebank:tasks",
            task.task_name
        )

        return {
            "message": "Task added to queue",
            "task_name": task.task_name
        }

    except Exception:
        raise HTTPException(
            status_code=500,
            detail="Task could not be added"
        )
