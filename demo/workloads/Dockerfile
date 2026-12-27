FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
USER 65534:65534
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
CMD ["python", "app.py"]
