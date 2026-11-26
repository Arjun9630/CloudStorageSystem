import sys
import os
import pytest
from httpx import AsyncClient, ASGITransport

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../backend")))

from fastapi import FastAPI
from middleware import SecurityHeadersMiddleware, SuspiciousQueryMiddleware, IPBanMiddleware, VIOLATION_LIMIT

def create_test_app():
    app = FastAPI()
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(SuspiciousQueryMiddleware)
    app.add_middleware(IPBanMiddleware)

    @app.get("/test")
    def test_endpoint():
        return {"status": "ok"}

    return app

@pytest.mark.asyncio
async def test_security_headers_present():
    app = create_test_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        response = await client.get("/test")

    assert response.status_code == 200
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert "default-src" in response.headers["Content-Security-Policy"]
    assert "Strict-Transport-Security" in response.headers

@pytest.mark.asyncio
async def test_suspicious_query_blocked():
    app = create_test_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # SQL Injection attempt in query string
        sqli_response = await client.get("/test?id=1%20UNION%20SELECT%20password%20FROM%20users")
        assert sqli_response.status_code == 403
        assert "Suspicious query" in sqli_response.json()["detail"]

        # XSS attempt in query string
        xss_response = await client.get("/test?q=%3Cscript%3Ealert(1)%3C/script%3E")
        assert xss_response.status_code == 403

        # Path traversal attempt
        traversal_response = await client.get("/test?file=../../etc/shadow")
        assert traversal_response.status_code == 403

@pytest.mark.asyncio
async def test_ip_ban_after_repeated_violations():
    app = create_test_app()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Trigger 5 distinct violations
        for i in range(VIOLATION_LIMIT):
            res = await client.get(f"/test?attack=UNION%20SELECT%20{i}")
            assert res.status_code == 403

        # The next benign request must be rejected because the IP is banned
        banned_res = await client.get("/test")
        assert banned_res.status_code == 403
        assert "banned" in banned_res.json()["detail"].lower()
