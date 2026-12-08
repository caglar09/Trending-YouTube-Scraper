FROM nginx:stable-alpine
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY index.html styles.css app.js workers.js /usr/share/nginx/html/
EXPOSE 8080
