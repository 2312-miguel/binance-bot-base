FROM python:3.12-slim

# Logs sin buffer (se ven en tiempo real) y sin ficheros .pyc
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Instalar dependencias primero (mejor cache de capas)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Codigo y configuracion por defecto
COPY src/ ./src/
COPY run.py config.yaml ./

# Ejecutar como usuario no root
RUN useradd --create-home bot && chown -R bot:bot /app
USER bot

# 'python run.py' es el comando base; los argumentos (--dry-run, --status,
# --close-all) se pasan al lanzar el contenedor.
ENTRYPOINT ["python", "run.py"]
CMD []
