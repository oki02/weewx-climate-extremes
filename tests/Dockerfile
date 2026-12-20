# Run the tests without a local Python setup:  docker build -f tests/Dockerfile -t climate-extremes-test . && docker run --rm climate-extremes-test
FROM python:3.12-slim
ENV TZ=Europe/Vienna PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* \
 && pip install --no-cache-dir "weewx==5.*" ephem
COPY . /src
WORKDIR /src
CMD ["sh", "tests/run.sh"]
