import logging
import json
import time
import uuid
import os
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi import Request

# Initialize Sentry if SENTRY_DSN is provided in environment
SENTRY_DSN = os.getenv("SENTRY_DSN")
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.fastapi import FastApiIntegration
        sentry_sdk.init(
            dsn=SENTRY_DSN,
            integrations=[FastApiIntegration()],
            traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0.2")),
            environment=os.getenv("ENVIRONMENT", "production"),
            send_default_pii=False,
        )
        logging.info("Sentry monitoring successfully initialized.")
    except Exception as e:
        logging.warning(f"Failed to initialize Sentry: {e}")

class StructuredJSONFormatter(logging.Formatter):
    """Formats log records as compact JSON objects for production log aggregators."""
    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            "timestamp": self.formatTime(record, self.datefmt),
            "level": record.levelname,
            "name": record.name,
            "message": record.getMessage(),
        }
        if hasattr(record, "request_id"):
            log_obj["request_id"] = record.request_id
        if hasattr(record, "client_ip"):
            log_obj["client_ip"] = record.client_ip
        if record.exc_info:
            log_obj["exception"] = self.formatException(record.exc_info)
        return json.dumps(log_obj)

def setup_logging():
    """Configures structured logging for the application."""
    root_logger = logging.getLogger()
    if not root_logger.handlers:
        handler = logging.StreamHandler()
        if os.getenv("LOG_FORMAT", "text").lower() == "json":
            handler.setFormatter(StructuredJSONFormatter())
        else:
            handler.setFormatter(logging.Formatter("[%(asctime)s] %(levelname)s in %(name)s: %(message)s"))
        root_logger.addHandler(handler)
        root_logger.setLevel(logging.INFO)

class RequestTracingMiddleware(BaseHTTPMiddleware):
    """
    Assigns an X-Request-ID to every request, tracks response latency,
    and logs request metadata in structured format.
    """
    async def dispatch(self, request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())
        request.state.request_id = req_id
        start_time = time.time()

        response = await call_next(request)

        duration_ms = round((time.time() - start_time) * 1000, 2)
        response.headers["X-Request-ID"] = req_id

        # Skip spamming logs for static assets
        if not request.url.path.startswith("/assets"):
            client_ip = request.client.host if request.client else "unknown"
            logging.getLogger("access").info(
                f"{request.method} {request.url.path} -> {response.status_code} ({duration_ms}ms)",
                extra={"request_id": req_id, "client_ip": client_ip}
            )

        return response
