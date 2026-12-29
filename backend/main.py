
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
from decimal import Decimal
from fastapi import Request
from backend.audit import create_audit_log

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


class AccountCreate(BaseModel):
    currency: str = Field(default="TRY", min_length=3, max_length=3)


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


class DepositRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)

class WithdrawRequest(BaseModel):
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)

class TransferRequest(BaseModel):
    to_account_id: int
    amount: Decimal = Field(gt=0, max_digits=18, decimal_places=2)
    description: str | None = None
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

@app.post("/accounts/{account_id}/transfer")
def transfer_money(
    account_id: int,
    transfer: TransferRequest,
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    if account_id == transfer.to_account_id:
        raise HTTPException(
            status_code=400,
            detail="Source and destination accounts must be different"
        )

    conn = get_connection()

    try:
        with conn.cursor() as cur:
            # Kullanıcının müşteri ID'sini bul
            cur.execute(
                "SELECT customer_id FROM users WHERE id = %s",
                (current_user["id"],)
            )
            customer = cur.fetchone()

            if not customer:
                raise HTTPException(
                    status_code=404,
                    detail="Customer not found"
                )

            # Her iki hesabı da kilitleyerek oku
            cur.execute(
                """
                SELECT id, customer_id, currency, balance
                FROM accounts
                WHERE id IN (%s, %s)
                ORDER BY id
                FOR UPDATE
                """,
                (account_id, transfer.to_account_id)
            )
            accounts = {row[0]: row for row in cur.fetchall()}

            source = accounts.get(account_id)
            destination = accounts.get(transfer.to_account_id)

            if not source or not destination:
                raise HTTPException(
                    status_code=404,
                    detail="Account not found"
                )

            if source[1] != customer[0]:
                raise HTTPException(
                    status_code=403,
                    detail="You do not own the source account"
                )

            if source[2] != destination[2]:
                raise HTTPException(
                    status_code=400,
                    detail="Account currencies do not match"
                )

            if source[3] < transfer.amount:
                raise HTTPException(
                    status_code=400,
                    detail="Insufficient balance"
                )

            # Gönderen hesaptan düş
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance - %s
                WHERE id = %s
                """,
                (transfer.amount, account_id)
            )

            # Alıcı hesaba ekle
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance + %s
                WHERE id = %s
                """,
                (transfer.amount, transfer.to_account_id)
            )

            # Transfer kaydını oluştur
            cur.execute(
                """
                INSERT INTO transactions
                (from_account_id, to_account_id, amount,
                 currency, description, status)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    account_id,
                    transfer.to_account_id,
                    transfer.amount,
                    source[2],
                    transfer.description,
                    "completed"
                )
            )
            transaction_id = cur.fetchone()[0]

        create_audit_log(
            conn,
            current_user["id"],
            "MONEY_TRANSFER",
            (
                f"Transferred {transfer.amount} {source[2]} "
                f"from account {source[0]} "
                f"to account {destination[0]}"
            ),
            request.client.host if request.client else None
        )

        conn.commit()

        return {
            "message": "Transfer completed successfully",
            "transaction_id": transaction_id,
            "from_account_id": account_id,
            "to_account_id": transfer.to_account_id,
            "amount": str(transfer.amount),
            "currency": source[2],
            "status": "completed"
        }

    except HTTPException:
        conn.rollback()
        raise

    except Exception:
        conn.rollback()
        raise HTTPException(
            status_code=500,
            detail="Transfer failed"
        )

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

@app.post("/accounts", status_code=201)
def create_account(
    account: AccountCreate,
    current_user: dict = Depends(get_current_user)
):
    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT customer_id FROM users WHERE id = %s",
                (current_user["id"],)
            )
            customer = cur.fetchone()

            if not customer:
                raise HTTPException(
                    status_code=404,
                    detail="Customer not found"
                )

            cur.execute(
                """
                INSERT INTO accounts
                (customer_id, account_number, currency)
                VALUES (%s, %s, %s)
                RETURNING id, account_number, currency, balance
                """,
                (
                    customer[0],
                    "CB" + str(__import__("secrets").randbelow(10**10)).zfill(10),
                    account.currency.upper()
                )
            )
            new_account = cur.fetchone()

        conn.commit()

        return {
            "id": new_account[0],
            "account_number": new_account[1],
            "currency": new_account[2],
            "balance": str(new_account[3])
        }

    except Exception:
        conn.rollback()
        raise

    finally:
        conn.close()

@app.get("/transactions")
def get_transactions(
    current_user: dict = Depends(get_current_user)
):
    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    t.id,
                    t.from_account_id,
                    t.to_account_id,
                    t.amount,
                    t.currency,
                    t.description,
                    t.status,
                    t.created_at
                FROM transactions t
                WHERE EXISTS (
                    SELECT 1
                    FROM accounts a
                    JOIN users u ON u.customer_id = a.customer_id
                    WHERE u.id = %s
                    AND a.id IN (t.from_account_id, t.to_account_id)
                )
                ORDER BY t.created_at DESC
                """,
                (current_user["id"],)
            )

            rows = cur.fetchall()

        return [
            {
                "transaction_id": row[0],
                "from_account_id": row[1],
                "to_account_id": row[2],
                "amount": str(row[3]),
                "currency": row[4],
                "description": row[5],
                "status": row[6],
                "created_at": row[7].isoformat()
            }
            for row in rows
        ]

    finally:
        conn.close()

@app.post("/accounts/{account_id}/deposit")
def deposit_money(
    account_id: int,
    deposit: DepositRequest,
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance + %s
                WHERE id = %s
                AND customer_id = (
                    SELECT customer_id
                    FROM users
                    WHERE id = %s
                )
                RETURNING id, account_number, currency, balance
                """,
                (deposit.amount, account_id, current_user["id"])
            )

            account = cur.fetchone()

            if not account:
                raise HTTPException(
                    status_code=404,
                    detail="Account not found"
                )

        create_audit_log(
            conn,
            current_user["id"],
            "MONEY_DEPOSIT",
            f"Deposited {deposit.amount} {account[2]} to account {account[1]}",
            request.client.host if request.client else None
        )

        conn.commit()

        return {
            "message": "Money deposited successfully",
            "account_id": account[0],
            "account_number": account[1],
            "currency": account[2],
            "balance": str(account[3])
        }

    except HTTPException:
        conn.rollback()
        raise

    except Exception:
        conn.rollback()
        raise HTTPException(
            status_code=500,
            detail="Deposit failed"
        )

    finally:
        conn.close()

@app.post("/accounts/{account_id}/withdraw")
def withdraw_money(
    account_id: int,
    withdrawal: WithdrawRequest,
    request: Request,
    current_user: dict = Depends(get_current_user)
):
    conn = get_connection()

    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE accounts
                SET balance = balance - %s
                WHERE id = %s
                AND customer_id = (
                    SELECT customer_id
                    FROM users
                    WHERE id = %s
                )
                AND balance >= %s
                RETURNING id, account_number, currency, balance
                """,
                (
                    withdrawal.amount,
                    account_id,
                    current_user["id"],
                    withdrawal.amount
                )
            )

            account = cur.fetchone()

            if not account:
                raise HTTPException(
                    status_code=400,
                    detail="Account not found or insufficient balance"
                )

        create_audit_log(
            conn,
            current_user["id"],
            "MONEY_WITHDRAWAL",
            f"Withdrawn {withdrawal.amount} {account[2]} "
            f"from account {account[1]}",
            request.client.host if request.client else None
        )

        conn.commit()

        return {
            "message": "Money withdrawn successfully",
            "account_id": account[0],
            "account_number": account[1],
            "currency": account[2],
            "balance": str(account[3])
        }

    except HTTPException:
        conn.rollback()
        raise

    except Exception:
        conn.rollback()
        raise HTTPException(
            status_code=500,
            detail="Withdrawal failed"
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
