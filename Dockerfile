# Optional Docker packaging. Data lives in the /data volume, program files in
# /app; upgrades are done by replacing the image, never by touching /data.
FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY driveops ./driveops

ENV DRIVEOPS_DATA_DIR=/data \
    DRIVEOPS_HOST=0.0.0.0

VOLUME /data
# Default port hint; override with -p and DRIVEOPS_PORT as needed.
EXPOSE 8600

CMD ["python", "-m", "driveops", "serve"]
