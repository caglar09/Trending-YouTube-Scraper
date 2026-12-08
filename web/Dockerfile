FROM node:22-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY index.html vite.config.js ./
COPY src ./src
RUN npm run build
FROM nginx:stable-alpine
RUN apk add --no-cache apache2-utils
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY docker-entrypoint-auth.sh /docker-entrypoint.d/40-web-auth.sh
RUN chmod +x /docker-entrypoint.d/40-web-auth.sh
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
