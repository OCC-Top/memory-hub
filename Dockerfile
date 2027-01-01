FROM node:22-bookworm-slim AS ui
WORKDIR /ui
COPY package*.json ./
RUN npm ci --no-fund --no-audit
COPY src ./src
COPY index.html vite.config.js ./
RUN npm run build
FROM python:3.13-slim-trixie
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY hub ./hub
COPY scripts ./scripts
COPY --from=ui /ui/dist dist
USER 1000:1000
ENTRYPOINT ["python","-m","uvicorn","app:app","--host","0.0.0.0","--port","8444","--no-proxy-headers","--no-access-log","--ssl-keyfile","/config/server.key","--ssl-certfile","/config/server.crt"]
