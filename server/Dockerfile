# The relay as a container, for Google Cloud Run.
# Production releases use tools/deploy_relay.py from the repository root.
# Cloud Run builds this file, then starts the container and sends HTTPS requests to
# the port it gives in $PORT (8080 by default).
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY relay.py auth.py mail.py anthropic.py memory_scope.py cost_alerts.py ./
COPY dashboard/ ./dashboard/
# Log lines show up in Cloud Run right away instead of waiting in a buffer.
ENV PYTHONUNBUFFERED=1

# No content is logged: uvicorn's access log only shows method + path + status.
CMD exec uvicorn relay:app --host 0.0.0.0 --port ${PORT:-8080}
