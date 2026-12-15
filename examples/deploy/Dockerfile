# A mapso notebook served as an app by `marimo run`: the Python-server way to put a map
# on the web, for data too big for a WebAssembly page (see docs/user_guide/embedding.md).
#
# Build from the repository root:
#   docker build -f examples/deploy/Dockerfile -t mapso-app .
#   docker run -p 7860:7860 mapso-app        # then open http://localhost:7860
#
# Port 7860 is what a Hugging Face Space expects (a "Docker" Space: see README.md here).
# For your own app, swap the COPY of this repository for `pip install "mapso[marimo]"`
# and copy in your notebook.
FROM python:3.13-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --extra marimo

COPY examples/18_live_remote.py ./app.py

# a user that owns its working directory: mapso writes its tiles under the temp dir
# and DuckDB spills to .tmp in the cwd
RUN useradd --create-home app && chown -R app /app
USER app

EXPOSE 7860
CMD ["/app/.venv/bin/marimo", "run", "app.py", "--host", "0.0.0.0", "--port", "7860", "--headless"]
