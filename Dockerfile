FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml ./
COPY trend_research ./trend_research
RUN pip install --no-cache-dir ".[postgres]" && useradd --uid 10001 --create-home research && mkdir -p /app/data && chown -R research:research /app/data
USER research
CMD ["uvicorn", "trend_research.api:app", "--host", "0.0.0.0", "--port", "8000"]
