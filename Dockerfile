FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir "psycopg[binary]==3.2.13"
COPY server.py rules.py facts.py journal.py ./
ENV PORT=8000 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
USER nobody
CMD ["python", "-u", "server.py"]
