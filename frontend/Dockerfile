# Build the SPA, then serve the static output from nginx. The toolchain does not
# ship in the final image — it is nginx plus a few hundred KB of assets.

FROM node:20-alpine AS build

WORKDIR /build

# Copy manifests first so `npm ci` is cached and only re-runs when deps change.
COPY package.json package-lock.json* ./
# `npm ci` needs a lockfile; fall back to install so a fresh checkout still builds.
RUN if [ -f package-lock.json ]; then npm ci; else npm install; fi

COPY tsconfig.json vite.config.ts index.html ./
COPY src/ ./src/

# Type errors fail the build here rather than surfacing as a blank page later.
RUN npm run build


FROM nginx:1.27-alpine AS runtime

# The nginx image runs envsubst over /etc/nginx/templates/*.template at start
# and writes the result to /etc/nginx/conf.d/. Only these two names are
# substituted, so `$host`, `$uri` and friends survive untouched.
ENV NGINX_ENVSUBST_TEMPLATE_SUFFIX=.template \
    NGINX_ENVSUBST_FILTER="API_TOKEN|API_UPSTREAM" \
    API_UPSTREAM=http://api:8000

COPY nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /build/dist /usr/share/nginx/html

# Listens on 8080 so it can run unprivileged; nginx:alpine ships an nginx user.
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD wget -qO- http://127.0.0.1:8080/ >/dev/null || exit 1
