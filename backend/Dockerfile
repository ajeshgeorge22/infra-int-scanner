FROM python:3.12-slim
WORKDIR /srv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1

# Dependencies first, so that a code change does not reinstall them.
COPY pyproject.toml constraints.txt ./
RUN mkdir app && touch app/__init__.py \
    && pip install --no-cache-dir --constraint constraints.txt . \
    && pip uninstall --yes infra-intelligence-backend \
    && rm -rf app build *.egg-info

COPY app ./app
USER 65534:65534
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-graceful-shutdown", "10"]
