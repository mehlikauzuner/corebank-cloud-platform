def create_audit_log(
    conn,
    user_id: int,
    action: str,
    details: str = None,
    ip_address: str = None
):
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO audit_logs
            (user_id, action, details, ip_address)
            VALUES (%s, %s, %s, %s)
            """,
            (user_id, action, details, ip_address)
        )