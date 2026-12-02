# Docker Compose 部署（W5-V2）

目标是用一条命令在本地干净环境启动应用与 MySQL，不依赖宿主机的 Python、
虚拟环境和便携 MySQL。当前方案面向本地单机演示，不是公网生产部署模板。

## 架构

```text
浏览器
  │ http://127.0.0.1:8010
  ▼
app 容器（travel-agent-app）
  ├─ FastAPI + 前端静态资源
  ├─ /data 持久卷：Checkpoint、会话密钥、登录密码
  └─ 访问宿主机 Ollama：host.docker.internal:11434
  ▼
mysql 容器（mysql:8.4）
  └─ 仅容器内网 3306，不映射宿主端口
```

- 应用端口只绑定 `127.0.0.1:8010`，局域网无法直接访问。
- MySQL 不暴露宿主端口，只能被同一 Compose 网络内的应用访问。
- `mysql-data` 保存业务数据；`app-data` 保存 SQLite Checkpoint 与自动生成的凭据。
- 首次启动执行 `deploy/schema.sql`；已有数据卷不会重复初始化。

## 前置条件

- Docker Desktop 已安装并启动，使用 Linux 容器模式。
- 可选：宿主机运行 Ollama 且已拉取 `qwen3:8b`。
- 不需要本机 Python、`uv` 或便携 MySQL。

## 启动

在仓库根目录执行：

```powershell
docker compose -f deploy/docker-compose.yml up -d --build
```

首次构建需要下载基础镜像和 Python 依赖。等待两个服务都变为 `healthy`：

```powershell
docker compose -f deploy/docker-compose.yml ps
```

验证健康检查：

```powershell
Invoke-RestMethod http://127.0.0.1:8010/health
```

期望 `database`、`checkpoint`、`auth` 均为 `ok`；Ollama 可用时 `llm` 为 `ok`，
不可用时为 `degraded`，但应用仍应正常启动。

## 登录

首次启动会自动生成随机密码，写入 `app-data` 卷：

```powershell
docker compose -f deploy/docker-compose.yml exec app cat /data/docker-password.txt
```

默认用户名为 `traveler`，登录页为 <http://127.0.0.1:8010/login>。
重启容器不会更换密码；会话密钥同样持久化在 `/data/session-secret`。

也可以复制 `deploy/.env.docker.example` 为 `deploy/.env.docker`，显式设置
`MYSQL_PASSWORD`、`AUTH_PASSWORD_HASH`、`SESSION_SECRET`、云端模型 Key 等。
显式提供密码哈希时，容器不会再生成 `docker-password.txt`。

## 常用操作

```powershell
# 查看日志
docker compose -f deploy/docker-compose.yml logs -f app

# 重启应用（保留数据）
docker compose -f deploy/docker-compose.yml restart app

# 停止容器（保留数据卷）
docker compose -f deploy/docker-compose.yml down

# 停止并删除数据卷（会清空 MySQL、Checkpoint 与自动密码）
docker compose -f deploy/docker-compose.yml down -v
```

`down -v` 只用于确认可以彻底重建的本地演示环境；执行前确认不需要保留数据。

## 验收记录（2026-12-02）

```text
镜像构建：travel-agent-app:latest 成功
容器状态：app healthy，mysql healthy
健康检查：status=ok, database=ok, checkpoint=ok, auth=ok, llm=ok
模型标签：ollama:qwen3:8b
数据库表：messages / plans / runs / trips / users
登录：POST /auth/login 返回 200 与 {"ok":true,"next":"/"}
页面：GET / 返回 200（登录后），GET /login 返回 200
持久化：docker compose restart app 后密码不变，健康检查仍为 ok
```

## 排查：构建时继承了宿主机代理

如果宿主机设置了 `HTTP_PROXY=http://127.0.0.1:7897`，Docker 构建可能把该地址
带入构建容器。容器内的 `127.0.0.1` 指向容器自身，于是 `pip` 访问失败。

处理方式：

- `deploy/docker-compose.yml` 的 build args 默认传入空代理，并设置 `NO_PROXY=*`；
- `deploy/Dockerfile` 的健康检查只用 Python 标准库，不额外安装 `curl`；
- 如需在构建时使用代理，显式设置 `BUILD_HTTP_PROXY` / `BUILD_HTTPS_PROXY` 为容器可达地址，
  不要直接复用宿主机回环地址。

## 已知边界

- 容器内是 HTTP，仅绑定 `127.0.0.1`；公网部署仍需要反向代理、域名与 CA 证书。
- 仍是单用户登录，不做注册、找回密码与多租户隔离。
- 默认连接宿主机 Ollama；没有 Ollama 时健康检查会显示 `llm=degraded`。
- 高德 Key 可选；不配置时使用内置景点快照并标注来源。
- 该方案用于本地可复现演示，不等于生产级高可用、备份与监控方案。
