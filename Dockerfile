FROM python:3.12-slim

ARG DEBIAN_FRONTEND=noninteractive

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
       dvisvgm \
       fonts-dejavu-core \
       fonts-liberation \
       graphviz \
       libcairo2 \
       libpangocairo-1.0-0 \
       libreoffice-impress \
       texlive-latex-base \
       texlive-latex-extra \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt ./
RUN pip install --upgrade pip && pip install --requirement requirements.txt
COPY compiler ./compiler
COPY examples ./examples
COPY schemas ./schemas

RUN useradd --create-home --uid 10001 lectureforge \
    && mkdir -p /app/local-data \
    && chown -R lectureforge:lectureforge /app
USER lectureforge

EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)" || exit 1

CMD ["python", "-m", "compiler.app.main", "serve", "--host", "0.0.0.0", "--port", "8080"]
