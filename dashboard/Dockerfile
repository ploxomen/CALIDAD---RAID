FROM node:20-alpine

RUN apk add --no-cache python3 make g++ postgresql-client

WORKDIR /app

COPY package.json ./
RUN npm install --legacy-peer-deps

COPY . .

RUN ls -la node_modules | head -5

EXPOSE 3000

CMD ["node", "server.js"]