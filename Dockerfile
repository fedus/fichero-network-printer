FROM python:3.13-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY fichero fichero
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# Docker gives the shared folder these permissions. Both containers run as different users.
RUN mkdir -m 1777 /run/fichero
# "nobody" has no rights. It can't be a made-up user: the message bus of the host only talks to users that the host knows.
USER 65534:65534
ENTRYPOINT ["python", "-m", "fichero"]
