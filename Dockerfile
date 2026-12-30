# One container: the app plus LibreOffice (page counts and PDFs) and pdftoppm (pictures of the pages). See "Run in a
# container" in README.md.
FROM python:3.12.16-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends libreoffice-writer fonts-liberation fonts-crosextra-carlito poppler-utils \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
COPY pyproject.toml constraints.txt ./
COPY app ./app
RUN pip install --no-cache-dir -c constraints.txt . && rm -rf build ./*.egg-info
COPY rulebooks/ela_prefix_spelling.v1.json ./rulebooks/

RUN useradd --create-home app && mkdir -p var/jobs skin && chown -R app:app var rulebooks
USER app

# On a server, client files go 24 hours after last use, and there is a backup a day. (Both are off in the app itself.)
ENV JOB_TTL_HOURS=24 BACKUP_DAYS=7

# The skin (skin/template.docx) is client data: mount it, never bake it into the image.
VOLUME ["/srv/var", "/srv/rulebooks"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
