FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY fichero fichero
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# "nobody" has no rights. It can't be a made-up user: the message bus of the host only talks to users that the host knows.
USER 65534:65534
ENTRYPOINT ["python", "-m", "fichero"]
