# 固定补丁版本和摘要，保证构建可复现；由 Dependabot 每周提 PR 更新
FROM python:3.14.10-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt .
# requirements.txt 是带哈希的锁文件，--require-hashes 拒绝任何未登记的包
RUN pip install --no-cache-dir --require-hashes -r requirements.txt
COPY anti_tracking_bot ./anti_tracking_bot
# 移植的代码按 MIT 许可证要求附带声明
COPY LICENSE THIRD_PARTY_NOTICES.md ./

# 预先建好缓存目录并交给 bot 用户，挂载命名卷时会继承这个属主
RUN useradd -m bot && mkdir -p /home/bot/.cache && chown bot:bot /home/bot/.cache
USER bot
ENV CLEARURLS_CACHE=/home/bot/.cache/clearurls.json

# 健康检查：运行时每 30 秒更新 /tmp 下的心跳文件，超过 120 秒没更新判为 unhealthy（anti_tracking_bot/healthcheck.py）。
# Docker 只标记状态，不会自动重启容器
ENV ANTI_TRACKING_BOT_HEARTBEAT_FILE=/tmp/anti-tracking-bot-heartbeat \
    ANTI_TRACKING_BOT_HEARTBEAT_MAX_AGE=120
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "anti_tracking_bot.healthcheck"]

# 版本号（anti_tracking_bot/version.py）：CI 构建时传入 git 标签名（DEV 推送为 dev）和提交号；放在最后，换版本只重建这一层
ARG ANTI_TRACKING_BOT_VERSION=""
ARG ANTI_TRACKING_BOT_COMMIT=""
ENV ANTI_TRACKING_BOT_VERSION=$ANTI_TRACKING_BOT_VERSION \
    ANTI_TRACKING_BOT_COMMIT=$ANTI_TRACKING_BOT_COMMIT

CMD ["python", "-m", "anti_tracking_bot"]
