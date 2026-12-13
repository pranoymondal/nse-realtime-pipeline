FROM python:3.12-slim
RUN useradd --create-home app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py watchlist.csv ./
# SmartAPI writes a logs/ folder in the working directory -> let the app user own /app
RUN mkdir -p /app/logs && chown -R app:app /app
USER app
CMD ["python", "-u", "producer.py"]