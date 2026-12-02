# Docker file lists all the commands needed to setup a fresh linux instance to
# run the application specified. docker-compose does not use this.

# Grab a python image
FROM python:3.15
SHELL ["/bin/bash", "--login", "-c"]

# Just needed for all things python (note this is setting an env variable)
ENV PYTHONUNBUFFERED=1
# Needed for correct settings input
ENV IN_DOCKER=1
# Makes run-asgi.py bind Daphne to /tmp/asgi.socket for nginx (not TCP)
ENV USING_NGINX=1
ENV PIP_ROOT_USER_ACTION=ignore
ENV NPM_CONFIG_UPDATE_NOTIFIER=false

# Setup OS packages, nvm, and Python packaging tools (cached unless base image changes)
RUN apt-get update && apt-get install -y --no-install-recommends curl nginx ca-certificates gnupg lsb-release \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc --fail https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && . /etc/os-release && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-18 \
    && rm -rf /var/lib/apt/lists/* \
    && curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.39.7/install.sh | bash \
    && git config --global url."https://".insteadOf git:// \
    && pip install --no-cache-dir --upgrade pip pipenv

WORKDIR /tcd

# Install Node version (cached unless .nvmrc changes)
COPY .nvmrc /tcd/
RUN nvm install && nvm use

# Install Python dependencies (cached unless Pipfile/Pipfile.lock change)
COPY Pipfile Pipfile.lock /tcd/
RUN pipenv install --system --skip-lock

# Install Node dependencies (cached unless package.json/package-lock.json change)
COPY package.json package-lock.json /tcd/
RUN npm ci --no-audit --no-fund --loglevel=error

# Copy application source last so code edits skip dependency installs
COPY . /tcd/

# Compile static files and ensure startup scripts are executable
RUN chmod +x ./bin/docker-*.sh \
    && npm run build \
    && DISABLE_SENTRY=1 python ./tabbycat/manage.py collectstatic --noinput -v 0

EXPOSE 8000
CMD ["./bin/docker-run-honcho.sh"]
