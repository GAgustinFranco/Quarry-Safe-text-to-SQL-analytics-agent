# Quarry web image. Build context: apps/web. QUARRY_API_URL is read at build time because
# Next.js bakes the /api rewrite destination into the build.
FROM node:24-slim

WORKDIR /app
ENV NEXT_TELEMETRY_DISABLED=1

COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG QUARRY_API_URL=http://localhost:8000
ENV QUARRY_API_URL=$QUARRY_API_URL
RUN npm run build

ENV NODE_ENV=production
USER node
EXPOSE 3000
CMD ["sh", "-c", "exec npx next start -H 0.0.0.0 -p ${PORT:-3000}"]
