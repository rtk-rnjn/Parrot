
FROM python:3.15-slim

WORKDIR /app

RUN python -m pip install --no-cache-dir uv

COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --extra re2 --no-install-project

COPY . .

CMD ["uv", "run", "--frozen", "--no-dev", "--extra", "re2", "python", "main.py"]
