FROM python:3.12-slim
RUN pip install --no-cache-dir fastapi==0.136.3 uvicorn==0.49.0 'psycopg[binary]==3.2.13'
WORKDIR /app
RUN pip install --no-cache-dir jinja2==3.1.6 python-multipart==0.0.30
COPY __init__.py api.py knowledge.py memory.py recall.py guide.py journal.py /app/commonplace/
COPY check.py portal.py /app/commonplace/
COPY templates /app/commonplace/templates
COPY static /app/commonplace/static
RUN chmod -R a+rX /app/commonplace
ENV PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
CMD ["python","-m","commonplace.api"]
