# RiskHub Frontend Dockerfile
# Multi-stage build for optimized production image

# =============================================================================
# Stage 1: Build React application
# =============================================================================
FROM node:24-alpine@sha256:0b019592717d952c939500c73f855a8441f7b6d0b9ad4b4cdcaf086c7de477c4 AS builder

WORKDIR /app

# Copy package files
COPY package.json package-lock.json ./

# Install dependencies fresh in container (avoids architecture mismatch).
# The current lint toolchain includes an ESLint/plugin peer range that is
# narrower than the pinned container npm resolver, so keep the lockfile install
# but allow legacy peer resolution inside the Docker build path.
RUN npm ci --include=dev --legacy-peer-deps

# Copy source code (excluding node_modules via .dockerignore)
COPY . .

# Remove any local node_modules that might have been copied
RUN rm -rf node_modules/.cache

# Build for production
RUN npm run build

# =============================================================================
# Stage 2: Production nginx server
# =============================================================================
FROM nginx:alpine@sha256:25a0ee122bb000ec1286aa01f6dd34c8e01fb1a2c730e723398c513093cdc2c8 AS runtime

# Patch base OS packages to the latest point releases on every rebuild so that
# CVEs fixed in Alpine's stable branch (including OpenSSL fixes) get picked up
# automatically, not just at the next manual digest bump. Then keep the runtime
# to plain nginx: the official Alpine image ships optional dynamic modules and
# their image/curl dependencies that this SPA does not use.
RUN apk upgrade --no-cache && \
    apk del --no-cache \
    curl \
    nginx-module-acme \
    nginx-module-geoip \
    nginx-module-image-filter \
    nginx-module-njs \
    nginx-module-xslt

# Keep the root-owned config readable by nginx even with a restrictive checkout umask.
COPY --chmod=0644 nginx.conf /etc/nginx/nginx.conf
COPY --chmod=0755 nginx/40-riskhub-server-name.sh /docker-entrypoint.d/40-riskhub-server-name.sh
COPY --chmod=0644 nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf

# Copy built static files from builder
COPY --from=builder /app/dist /usr/share/nginx/html

# COPY --chmod may set the same mode on a newly created parent directory.
RUN chmod 0755 /etc/nginx/snippets && \
    addgroup -g 1001 -S riskhub && \
    adduser -S riskhub -u 1001 -G riskhub && \
    chown -R riskhub:riskhub /usr/share/nginx/html && \
    chown -R riskhub:riskhub /var/cache/nginx && \
    chown -R riskhub:riskhub /var/log/nginx && \
    touch /var/run/nginx.pid && \
    chown -R riskhub:riskhub /var/run/nginx.pid

# Run runtime as non-root (install_frontend.sh grants NET_BIND_SERVICE for port 80)
USER riskhub

# Health check
HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD ["wget", "-Y", "off", "-q", "--spider", "http://127.0.0.1/nginx-health"]

# Expose port
EXPOSE 80

# Run nginx
CMD ["nginx", "-g", "daemon off;"]
