# mixaggio_pannello: interfaccia e API (Starlette). Leggero: niente torch, niente ffmpeg, niente numpy.
FROM python:3.13-slim AS dipendenze
COPY requirements-pannello.txt .
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary=:all: -r requirements-pannello.txt \
 && pip check && pip uninstall -y pip

FROM python:3.13-slim AS dipendenze_prove
COPY requirements-prove.txt .
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary=:all: --target /prove -r requirements-prove.txt

FROM python:3.13-slim AS finale
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
RUN apt-get update && apt-get -y upgrade && rm -rf /var/lib/apt/lists/* \
 && pip uninstall -y pip \
 && useradd -M -u 1000 mixaggio \
 && mkdir -p /dati /audio /copie /sorgenti && chown 1000:1000 /dati /audio /copie
COPY --from=dipendenze /usr/local/lib/python3.13/site-packages/ /usr/local/lib/python3.13/site-packages/
WORKDIR /app
COPY comune/ comune/
COPY pannello/ pannello/
# il codice si compila e, appena esiste, pannello/app.py deve anche importarsi: un errore ferma la costruzione
RUN chmod -R a+rX,go-w /app && python -m compileall -q /app >/dev/null && find /app -name __pycache__ -prune -exec rm -rf {} + \
 && python -c "import comune.schema, comune.archivio, comune.percorsi, starlette, uvicorn" \
 && if [ -f pannello/app.py ]; then MIXAGGIO_DATI=/tmp/d MIXAGGIO_AUDIO=/tmp/a python -c "import pannello.app" && rm -rf /tmp/d /tmp/a; fi \
 && ! python -c "import pip" 2>/dev/null
USER 1000:1000
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 CMD ["python", "-m", "comune.salute", "pannello"]
CMD ["python", "-m", "uvicorn", "pannello.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-server-header", "--no-proxy-headers", "--timeout-graceful-shutdown", "5"]

# docker build --target prove -f pannello/Dockerfile -t mixaggio_pannello:prove .
FROM finale AS prove
ENV PYTHONPATH=/prove
COPY --from=dipendenze_prove /prove /prove
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]

# ultimo stadio = quello costruito senza --target
FROM finale
