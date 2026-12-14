FROM python:3.12-slim
RUN pip install --no-cache-dir fastapi==0.136.3 uvicorn==0.49.0 'psycopg[binary]==3.2.13'
WORKDIR /app
COPY __init__.py api.py knowledge.py /app/commonplace/
ENV PYTHONDONTWRITEBYTECODE=1
USER 1000:1000
CMD ["python","-m","commonplace.api"]
