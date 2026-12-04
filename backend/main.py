
import json

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, EmailStr

from database import get_connection
from redis_client import redis_client

app = FastAPI(title="CoreBank API")


class CustomerCreate(BaseModel):
    full_name: str
    email: EmailStr


class TaskCreate(BaseModel):
    task_name: str


@app.get("/")
def home():
    return {"message": "Welcome to CoreBank Banking System"}


@app.get("/health")
def health_check():
    return {"status": "healthy"}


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
