#!/bin/bash
set -e

# Start PostgreSQL normally
exec docker-entrypoint.sh postgres
