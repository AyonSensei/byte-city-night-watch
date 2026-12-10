FROM python:3.13-slim
WORKDIR /app
COPY server.py rules.py facts.py ./
ENV PORT=8000 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8000
USER nobody
CMD ["python", "-u", "server.py"]
