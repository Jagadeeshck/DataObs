FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --uid 10001 --no-create-home demo
COPY *.py ./
USER 10001
ENTRYPOINT ["python", "app.py"]
