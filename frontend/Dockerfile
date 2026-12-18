FROM node:24-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html tsconfig.json vite.config.ts nginx.conf ./
COPY src ./src
ARG VITE_API_URL
ARG VITE_STORAGE_ORIGIN=""
RUN node -e "const fs = require('node:fs'), url = new URL(process.env.VITE_API_URL); \
    if (url.origin !== process.env.VITE_API_URL || !(url.protocol === 'https:' || \
    (url.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(url.hostname)))) \
    throw Error('Set VITE_API_URL to an HTTPS or loopback origin without a trailing slash'); \
    const storage = process.env.VITE_STORAGE_ORIGIN; \
    if (storage && (new URL(storage).origin !== storage || new URL(storage).protocol !== 'https:')) \
    throw Error('Use an HTTPS storage origin'); \
    fs.writeFileSync('nginx.conf', fs.readFileSync('nginx.conf', 'utf8').replaceAll('__STORAGE_ORIGIN__', storage).replaceAll('__API_ORIGIN__', url.origin))" \
    && npm run build

FROM nginxinc/nginx-unprivileged:stable-alpine
COPY --from=build /app/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist/ /usr/share/nginx/html/
USER 101
EXPOSE 8080
