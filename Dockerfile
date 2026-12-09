FROM python:3.12-slim

WORKDIR /app

RUN pip install --no-cache-dir uv

COPY pyproject.toml ./
COPY src ./src

RUN uv pip install --system --no-cache .

RUN mkdir -p /app/data

EXPOSE 8001 8002

CMD ["uvicorn", "ezer_mcp_agent.api:app", "--host", "0.0.0.0", "--port", "8002"]
