FROM python:3.12-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.8 /uv /usr/local/bin/
ENV UV_LINK_MODE=copy PLAYWRIGHT_BROWSERS_PATH=/opt/browsers PYTHONUNBUFFERED=1 PATH=/app/.venv/bin:$PATH
WORKDIR /app
COPY pyproject.toml uv.lock onboarding_questions.json letter-template.example.md apply-profile.example.json ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable && playwright install --with-deps chromium \
    && apt-get update && apt-get install -y --no-install-recommends gosu \
    && useradd --create-home career && uv cache clean && rm -rf /var/lib/apt/lists/*
CMD ["sh","-ec","umask 077 && install -d -m 700 -o career -g career /var/data/accounts && exec gosu career uvicorn career_agent.hosted:serve --factory --host 0.0.0.0 --port \"$PORT\" --no-access-log"]
