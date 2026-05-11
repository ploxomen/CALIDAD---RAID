FROM postgres:15-alpine

RUN apk add --no-cache bash curl

COPY entrypoint.sh /entrypoint-custom.sh
RUN chmod +x /entrypoint-custom.sh

CMD ["/entrypoint-custom.sh"]
