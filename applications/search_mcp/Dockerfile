# syntax=docker/dockerfile:1.7
FROM node:22-alpine
WORKDIR /app

COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci

COPY . .

ENV MCP_HTTP_PORT=8000
EXPOSE 8000

CMD ["npx", "tsx", "src/index.ts"]
