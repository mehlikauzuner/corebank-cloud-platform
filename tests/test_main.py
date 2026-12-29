from fastapi.testclient import TestClient

from backend.main import app
from unittest.mock import MagicMock, patch
from backend.main import app, get_current_user
from decimal import Decimal


client = TestClient(app)


def test_login_requires_credentials():
    response = client.post(
        "/auth/login",
        json={}
    )

    assert response.status_code == 422

def test_auth_me_requires_token():
    response = client.get("/auth/me")

    assert response.status_code == 401

def test_auth_me_rejects_invalid_token():
    response = client.get(
        "/auth/me",
        headers={"Authorization": "Bearer invalid_token"}
    )

    assert response.status_code == 401

def test_login_success():
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value

    mock_cursor.fetchone.return_value = (
        2,
        "test_user",
        "fake_password_hash",
        "customer"
    )

    with patch(
        "backend.main.get_connection",
        return_value=mock_conn
    ), patch(
        "backend.main.verify_password",
        return_value=True
    ), patch(
        "backend.main.create_access_token",
        return_value="test-access-token"
    ):

        response = client.post(
            "/auth/login",
            json={
                "username": "test_user",
                "password": "TestPassword123"
            }
        )

    assert response.status_code == 200
    assert response.json()["access_token"] == "test-access-token"
    assert response.json()["token_type"] == "bearer"

def test_login_wrong_password():
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value

    mock_cursor.fetchone.return_value = (
        2,
        "test_user",
        "fake_password_hash",
        "customer"
    )

    with patch(
        "backend.main.get_connection",
        return_value=mock_conn
    ), patch(
        "backend.main.verify_password",
        return_value=False
    ):

        response = client.post(
            "/auth/login",
            json={
                "username": "test_user",
                "password": "WrongPassword123"
            }
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid username or password"

def test_health_check():
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}

def test_home():
    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {
        "message": "Welcome to CoreBank Banking System"
    }

def test_deposit_success():
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value

    mock_cursor.fetchone.return_value = (
        1,
        "CB9510880497",
        "TRY",
        Decimal("650.00")
    )

    app.dependency_overrides[get_current_user] = lambda: {
        "id": 2,
        "role": "customer"
    }

    try:
        with patch(
            "backend.main.get_connection",
            return_value=mock_conn
        ), patch(
            "backend.main.create_audit_log"
        ) as mock_audit:

            response = client.post(
                "/accounts/1/deposit",
                json={"amount": "50.00"}
            )

        assert response.status_code == 200
        assert response.json()["message"] == "Money deposited successfully"
        assert response.json()["balance"] == "650.00"

        mock_audit.assert_called_once()
        mock_conn.commit.assert_called_once()

    finally:
        app.dependency_overrides.clear()

def test_withdraw_success():
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value

    mock_cursor.fetchone.return_value = (
        1,
        "CB9510880497",
        "TRY",
        Decimal("500.00")
    )

    app.dependency_overrides[get_current_user] = lambda: {
        "id": 2,
        "role": "customer"
    }

    try:
        with patch(
            "backend.main.get_connection",
            return_value=mock_conn
        ), patch(
            "backend.main.create_audit_log"
        ) as mock_audit:

            response = client.post(
                "/accounts/1/withdraw",
                json={"amount": "100.00"}
            )

        assert response.status_code == 200
        assert response.json()["message"] == "Money withdrawn successfully"
        assert response.json()["balance"] == "500.00"

        mock_audit.assert_called_once()
        assert mock_audit.call_args.args[2] == "MONEY_WITHDRAWAL"
        mock_conn.commit.assert_called_once()

    finally:
        app.dependency_overrides.clear()

def test_withdraw_insufficient_balance():
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value

    mock_cursor.fetchone.return_value = None

    app.dependency_overrides[get_current_user] = lambda: {
        "id": 2,
        "role": "customer"
    }

    try:
        with patch(
            "backend.main.get_connection",
            return_value=mock_conn
        ), patch(
            "backend.main.create_audit_log"
        ) as mock_audit:

            response = client.post(
                "/accounts/1/withdraw",
                json={"amount": "100000.00"}
            )

        assert response.status_code == 400
        assert response.json()["detail"] == (
            "Account not found or insufficient balance"
        )

        mock_audit.assert_not_called()
        mock_conn.rollback.assert_called_once()
        mock_conn.commit.assert_not_called()

    finally:
        app.dependency_overrides.clear()

def test_transfer_success():
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value

    mock_cursor.fetchone.side_effect = [
        (1,),
        (3,)
    ]

    mock_cursor.fetchall.return_value = [
        (1, 1, "TRY", Decimal("600.00")),
        (2, 2, "TRY", Decimal("200.00"))
    ]

    app.dependency_overrides[get_current_user] = lambda: {
        "id": 2,
        "role": "customer"
    }

    try:
        with patch(
            "backend.main.get_connection",
            return_value=mock_conn
        ), patch(
            "backend.main.create_audit_log"
        ) as mock_audit:

            response = client.post(
                "/accounts/1/transfer",
                json={
                    "to_account_id": 2,
                    "amount": "100.00",
                    "description": "Test transfer"
                }
            )

        assert response.status_code == 200
        assert response.json()["transaction_id"] == 3
        assert response.json()["status"] == "completed"

        mock_audit.assert_called_once()
        assert mock_audit.call_args.args[2] == "MONEY_TRANSFER"
        mock_conn.commit.assert_called_once()

    finally:
        app.dependency_overrides.clear()

def test_transfer_insufficient_balance():
    mock_conn = MagicMock()
    mock_cursor = mock_conn.cursor.return_value.__enter__.return_value

    mock_cursor.fetchone.return_value = (1,)

    mock_cursor.fetchall.return_value = [
        (1, 1, "TRY", Decimal("50.00")),
        (2, 2, "TRY", Decimal("200.00"))
    ]

    app.dependency_overrides[get_current_user] = lambda: {
        "id": 2,
        "role": "customer"
    }

    try:
        with patch(
            "backend.main.get_connection",
            return_value=mock_conn
        ), patch(
            "backend.main.create_audit_log"
        ) as mock_audit:

            response = client.post(
                "/accounts/1/transfer",
                json={
                    "to_account_id": 2,
                    "amount": "100.00",
                    "description": "Insufficient balance test"
                }
            )

        assert response.status_code == 400
        assert response.json()["detail"] == "Insufficient balance"

        mock_audit.assert_not_called()
        mock_conn.rollback.assert_called_once()
        mock_conn.commit.assert_not_called()

    finally:
        app.dependency_overrides.clear()