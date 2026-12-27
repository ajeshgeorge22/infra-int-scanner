# The test apps for Kubernetes: LLM gateway, live video and shop. ffmpeg encodes the live video stream.
FROM python:3.12-alpine
RUN apk add --no-cache ffmpeg
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
USER 65534:65534
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "llm.py"]
