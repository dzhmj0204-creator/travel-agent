#!/bin/sh
set -eu

# 首次启动生成登录密码与会话密钥，并保存在 /data 持久卷中。
# 生产环境应显式提供 AUTH_PASSWORD_HASH / SESSION_SECRET，而不是依赖自动生成。
if [ "${AUTH_ENABLED:-true}" = "true" ]; then
    mkdir -p /data

    if [ -z "${SESSION_SECRET:-}" ]; then
        if [ ! -s /data/session-secret ]; then
            python -c "import secrets; print(secrets.token_urlsafe(48))" > /data/session-secret
            chmod 600 /data/session-secret
        fi
        SESSION_SECRET="$(cat /data/session-secret)"
        export SESSION_SECRET
    fi

    if [ -z "${AUTH_PASSWORD_HASH:-}" ]; then
        if [ ! -s /data/docker-password.txt ]; then
            python -c "import secrets; print(secrets.token_urlsafe(15))" > /data/docker-password.txt
            chmod 600 /data/docker-password.txt
        fi
        AUTH_PASSWORD_HASH="$(
            python -c "from travel_agent.services.auth import hash_password; print(hash_password(open('/data/docker-password.txt', encoding='utf-8').read().strip()))"
        )"
        export AUTH_PASSWORD_HASH
        echo "Docker 登录用户: ${AUTH_USERNAME:-traveler}"
        echo "登录密码文件: /data/docker-password.txt"
        echo "读取方式: docker compose exec app cat /data/docker-password.txt"
    fi
fi

exec "$@"
