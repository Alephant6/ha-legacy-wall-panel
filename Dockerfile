FROM python:3.13-alpine
WORKDIR /app
COPY server.py ./
COPY www/ www/
RUN mkdir -p /data && chown 1000:1000 /data
USER 1000:1000
EXPOSE 8098
CMD ["python3", "-u", "server.py"]
