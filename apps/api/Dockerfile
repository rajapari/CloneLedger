# Build from the repository root: docker build -f apps/api/Dockerfile .
FROM python:3.12-slim AS build
RUN pip install --no-cache-dir uv==0.13.17
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY apps/api apps/api
COPY tools/simulator tools/simulator
RUN uv sync --frozen --no-dev --no-editable --package cloneledger

FROM python:3.12-slim
RUN useradd --system --uid 10001 cloneledger
COPY --from=build /opt/venv /opt/venv
COPY apps/api/alembic.ini /app/alembic.ini
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
USER cloneledger
EXPOSE 8000
CMD ["uvicorn", "--factory", "cloneledger.main:create_app", "--host", "0.0.0.0", "--port", "8000"]
