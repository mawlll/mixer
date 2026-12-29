# Sito di Mixer: nginx senza root, pagine di sola lettura dentro l'immagine. Prima: python sito/genera.py
FROM nginxinc/nginx-unprivileged:1.31.7-alpine-slim@sha256:a8cb0f33d51fa107c96fd2bd3a71aaf564ec131e9d2bdf8700944f0ed8b170d7
USER root
RUN apk upgrade --no-cache && rm -rf /etc/nginx/conf.d /docker-entrypoint.d /docker-entrypoint.sh /usr/share/nginx/html
COPY nginx/ /etc/nginx/
COPY pubblico/ /srv/sito/
RUN chown -R root:root /etc/nginx /srv/sito && chmod -R a+rX,go-w /etc/nginx /srv/sito
USER 101
EXPOSE 8080
ENTRYPOINT []
CMD ["nginx", "-g", "daemon off;"]
