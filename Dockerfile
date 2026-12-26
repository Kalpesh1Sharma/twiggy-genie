FROM python:3.12-slim
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock && pip check && useradd --uid 10001 --create-home genie && mkdir -m 0700 /state
COPY app.py commerce.py agent.py planner.py index.html ./
COPY genie/ ./genie/
COPY static/ ./static/
COPY data/ ./data/
COPY release-inputs.json setup_catalogue.py ./
ARG TWIGGY_DATASET_URL
RUN if [ ! -f data/dishes.json ]; then python -B setup_catalogue.py --official-download || exit 1; fi && python -B setup_catalogue.py --check
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PORT=8000 DB=/state/twiggy.db GENIE_PRODUCTION=true GENIE_DEBUG=false
STOPSIGNAL SIGTERM
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request,os; urllib.request.urlopen('http://127.0.0.1:'+os.environ['PORT']+'/health/ready',timeout=3)"
# PID 1 checks the mount, fixes only known state files and execs as genie.
ENTRYPOINT ["python","-I","-B","/app/genie/storage.py"]
