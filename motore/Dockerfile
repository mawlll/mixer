# mixaggio_operaio: motore audio (torch CPU, Demucs, matchering, ffmpeg, DeepFilterNet). A runtime la rete è spenta:
# i modelli entrano qui, scaricati dalle fonti ufficiali e controllati con sha256 fissati. Impronta diversa = si ferma.
FROM python:3.12-slim AS modelli
ADD --checksum=sha256:ba3fe64ae8ef66ac9a4857222ce48efbdc5eb3ad375cb79dd13debee5aaa4066 https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/f7e0c4bc-ba3fe64a.th /modelli/demucs/
ADD --checksum=sha256:e57c48e6b0e38af4f7118d7bd08c49f0a0c0edf7d09143bdd902ea0d237303e6 https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/d12395a8-e57c48e6.th /modelli/demucs/
ADD --checksum=sha256:ef3bcb9c8b40d14ae5d51b6db2587339cc12c6b77c0be151ce6d69002e087bf2 https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/92cfc3b6-ef3bcb9c.th /modelli/demucs/
ADD --checksum=sha256:f3cf25b222c4eed7cd49dd8b2c9597d50c18bd154090f7b919cfa5f93cf22c49 https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/04573f0d-f3cf25b2.th /modelli/demucs/
ADD --checksum=sha256:34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/5c90dfd2-34c22ccb.th /modelli/demucs/
# DeepFilterNet: il pacchetto Python è fermo al 2023 (niente Python 3.12, numpy < 2). Il programma ufficiale in Rust
# ha il modello dentro, è statico e non dipende da nulla.
ADD --checksum=sha256:70775e251eee44c0f2451a1e833326cf8bcbbe304d3e7cd12851e6fce72ef7da https://github.com/Rikorose/DeepFilterNet/releases/download/v0.5.6/deep-filter-0.5.6-x86_64-unknown-linux-musl /modelli/deep-filter
RUN chmod -R a+rX,go-w /modelli && chmod 755 /modelli/deep-filter

FROM python:3.12-slim AS dipendenze
COPY requirements-operaio.txt .
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary=:all: \
      --extra-index-url https://download.pytorch.org/whl/cpu -r requirements-operaio.txt \
 && pip uninstall -y pip \
 && rm -rf /usr/local/lib/python3.12/site-packages/torch/include /usr/local/lib/python3.12/site-packages/torch/test

FROM python:3.12-slim AS dipendenze_prove
COPY requirements-prove.txt .
RUN pip install --no-cache-dir --require-hashes --no-deps --only-binary=:all: --target /prove -r requirements-prove.txt

FROM python:3.12-slim AS finale
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp NUMBA_CACHE_DIR=/tmp/numba \
    MIXAGGIO_MODELLI=/modelli DEEP_FILTER=/usr/local/bin/deep-filter
RUN apt-get update && apt-get -y upgrade && apt-get install -y --no-install-recommends ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && pip uninstall -y pip \
 && useradd -M -u 1000 mixaggio \
 && mkdir -p /dati /audio /sorgenti /semaforo && chown 1000:1000 /dati /audio
COPY --from=dipendenze /usr/local/lib/python3.12/site-packages/ /usr/local/lib/python3.12/site-packages/
COPY --from=modelli /modelli/deep-filter /usr/local/bin/deep-filter
COPY --from=modelli /modelli/demucs /modelli/demucs
# le ricette dei due modelli (quali pesi e con che peso) arrivano dal pacchetto demucs stesso
RUN cp /usr/local/lib/python3.12/site-packages/demucs/remote/htdemucs_ft.yaml \
       /usr/local/lib/python3.12/site-packages/demucs/remote/htdemucs_6s.yaml /modelli/demucs/ \
 && chmod 644 /modelli/demucs/* \
 && python -c "import torch, demucs.pretrained, demucs.apply, matchering, pyloudnorm, scipy.signal, numba, soundfile, soxr" \
 && ! python -c "import pip" 2>/dev/null \
 && rm -rf /tmp/*
WORKDIR /app
COPY comune/ comune/
COPY motore/ motore/
# il codice si compila e, appena esiste, motore/operaio.py deve anche importarsi: un errore ferma la costruzione
RUN chmod -R a+rX,go-w /app && python -m compileall -q /app >/dev/null && find /app -name __pycache__ -prune -exec rm -rf {} + \
 && python -c "import comune.schema, comune.archivio, comune.percorsi" \
 && if [ -f motore/operaio.py ]; then MIXAGGIO_DATI=/tmp/d MIXAGGIO_AUDIO=/tmp/a python -c "import motore.operaio"; fi \
 && rm -rf /tmp/*
USER 1000:1000
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 CMD ["python", "-m", "comune.salute", "operaio"]
CMD ["python", "-m", "motore.operaio"]

# docker build --target prove -f motore/Dockerfile -t mixaggio_operaio:prove .
FROM finale AS prove
ENV PYTHONPATH=/prove
COPY --from=dipendenze_prove /prove /prove
CMD ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]

# ultimo stadio = quello costruito senza --target
FROM finale
