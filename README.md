# CMC Binance depth monitor

监控 CoinMarketCap 网页接口里的 Chainbase（C）在 Binance 的现货交易对 2% 深度。

默认检查：

- `C/USDT`
- `C/USDC`

告警条件：任一交易对的 `depthUsdPositiveTwo`（+2%）或 `depthUsdNegativeTwo`（-2%）小于 `30000` 美金。

数据源使用 CMC 币种 markets 接口：`/data-api/v3/cryptocurrency/market-pairs/latest?slug=chainbase`，再过滤 `exchangeSlug=binance`。这个和浏览器里 Chainbase 页面 Markets 表格一致。

## 本地测试

```bash
python3 monitor.py --once --dry-run --no-alert-only
```

只在触发告警时发送：

```bash
export TELEGRAM_BOT_TOKEN='YOUR_BOT_TOKEN'
export TELEGRAM_CHAT_IDS='FIRST_CHAT_ID,SECOND_CHAT_ID'
python3 monitor.py --once
```

`TELEGRAM_CHAT_IDS` 支持用逗号分隔多个群；旧的单群变量 `TELEGRAM_CHAT_ID` 仍兼容。

## 告警策略

- 默认每 1800 秒（半小时）检查一次。
- 默认只在触发阈值时发 Telegram：`ALERT_ONLY=true`。
- 默认开启二次确认：第一次低于阈值后等待 `CONFIRM_ALERT_SECONDS`，再拉一次 CMC。第二次仍然低于阈值才发送，减少瞬时盘口/CMC 抖动误报。
- 推荐线上值：`CONFIRM_ALERT_SECONDS=60`。

## Docker Compose 部署（推荐）

服务器上执行：

```bash
git clone https://github.com/Nowhitestar/cmc-depth-monitor.git
cd cmc-depth-monitor
cp deploy.env.example .env
nano .env
```

`deploy.env.example` 已配置两个目标群；复制后只需替换 `TELEGRAM_BOT_TOKEN`：

```env
TELEGRAM_BOT_TOKEN=YOUR_BOT_TOKEN
CRYPTO_SLUG=chainbase
EXCHANGE_SLUG=binance
PAIRS=C/USDT,C/USDC
THRESHOLD_USD=30000
INTERVAL_SECONDS=1800
CONFIRM_ALERT_SECONDS=60
ALERT_ONLY=true
```

启动：

```bash
docker compose up -d --build
```

查看日志：

```bash
docker compose logs -f
```

停止：

```bash
docker compose down
```

升级：

```bash
git pull
docker compose up -d --build
```

## 跳板机部署方式

假设：

- 跳板机：`jump-user@jump-host`
- 目标服务器：`server-user@target-host`

从你本机连目标服务器：

```bash
ssh -J jump-user@jump-host server-user@target-host
```

如果服务器不能直接访问 GitHub，就在你本机打包后经跳板机传过去：

```bash
git clone https://github.com/Nowhitestar/cmc-depth-monitor.git
cd cmc-depth-monitor
zip -r cmc-depth-monitor.zip . -x '.git/*' '.env' '__pycache__/*' '*.pyc'
scp -J jump-user@jump-host cmc-depth-monitor.zip server-user@target-host:/tmp/
ssh -J jump-user@jump-host server-user@target-host
```

在目标服务器上：

```bash
sudo mkdir -p /opt/cmc-depth-monitor
sudo unzip -o /tmp/cmc-depth-monitor.zip -d /opt/cmc-depth-monitor
cd /opt/cmc-depth-monitor
sudo cp deploy.env.example .env
sudo nano .env
sudo docker compose up -d --build
sudo docker compose logs -f
```

## 直接 Docker 运行

```bash
docker build -t cmc-depth-monitor .
docker run -d --name cmc-depth-monitor --restart unless-stopped \
  -e TELEGRAM_BOT_TOKEN='YOUR_BOT_TOKEN' \
  -e TELEGRAM_CHAT_IDS='FIRST_CHAT_ID,SECOND_CHAT_ID' \
  -e PAIRS='C/USDT,C/USDC' \
  -e CRYPTO_SLUG='chainbase' \
  -e EXCHANGE_SLUG='binance' \
  -e THRESHOLD_USD='30000' \
  -e INTERVAL_SECONDS='1800' \
  -e CONFIRM_ALERT_SECONDS='60' \
  -e ALERT_ONLY='true' \
  cmc-depth-monitor
```

如果群是 Telegram forum/topic，加：

```bash
-e TELEGRAM_MESSAGE_THREAD_ID='topic id'
```

## systemd 部署

把项目放到 `/opt/cmc-depth-monitor`，创建 `/etc/cmc-depth-monitor.env`：

```env
TELEGRAM_BOT_TOKEN=YOUR_BOT_TOKEN
TELEGRAM_CHAT_IDS=FIRST_CHAT_ID,SECOND_CHAT_ID
# 可选：forum/topic 的 message_thread_id
# TELEGRAM_MESSAGE_THREAD_ID=123
PAIRS=C/USDT,C/USDC
CRYPTO_SLUG=chainbase
EXCHANGE_SLUG=binance
THRESHOLD_USD=30000
INTERVAL_SECONDS=1800
CONFIRM_ALERT_SECONDS=60
ALERT_ONLY=true
```

创建 `/etc/systemd/system/cmc-depth-monitor.service`：

```ini
[Unit]
Description=CMC Binance depth monitor
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=/opt/cmc-depth-monitor
EnvironmentFile=/etc/cmc-depth-monitor.env
ExecStart=/usr/bin/python3 /opt/cmc-depth-monitor/monitor.py
Restart=always
RestartSec=10
User=nobody
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
```

启用：

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now cmc-depth-monitor
sudo journalctl -u cmc-depth-monitor -f
```

## 找 Telegram 群 chat_id

Bot API 不能让 bot 自己通过邀请链接加入群。需要：

1. 先把 bot 拉进群，允许发送消息。
2. 在群里发一条消息，例如 `/start@你的Bot用户名` 或随便一句测试。
3. 在服务器运行：

```bash
curl "https://api.telegram.org/bot$TELEGRAM_BOT_TOKEN/getUpdates"
```

在返回里找：

- `message.chat.id`：群 chat_id，一般是 `-100...`
- `message.message_thread_id`：如果是 topic 群，填到 `TELEGRAM_MESSAGE_THREAD_ID`
