FROM python:3.12-slim
WORKDIR /app
COPY . /app
VOLUME /data
EXPOSE 7777/tcp 7778/udp 7780/tcp
CMD ["python", "funkeyserver.py", "--data", "/data", "--no-console", "--admin-bind", "0.0.0.0"]
