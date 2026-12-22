FROM python:3.12-slim
WORKDIR /app
COPY . /app
VOLUME /data
EXPOSE 7777/tcp 7778/udp
CMD ["python", "funkeyserver.py", "--data", "/data", "--no-console"]
