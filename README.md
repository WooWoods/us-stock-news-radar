# US Stock News Radar（美股突发新闻雷达）

一个轻量、零服务器成本的美股情报抓取与推送项目，专为 **GitHub Actions 云端定时运行**设计。

它会直接抓取一手英文消息源，自动匹配你的自选股（含**子公司/并购标的别名**）以及高价值催化关键词（军工合同、并购要约、FDA/FAA 审批、增发稀释等），去重后推送到你的 **飞书 / 钉钉 / 企业微信** 群机器人。

---

## 核心功能

- **一手数据源覆盖**：
  - **SEC EDGAR `Form 8-K`**：自动将 10 位 CIK 映射为股票代码，自选股发 8-K 立即标为最高优先级（P1）。
  - **PR Newswire**：上市公司新闻专线一手稿。
  - **FinancialJuice / MarketWatch / CNBC**：宏观政策、美联储、盘前市场头条。
  - **Yahoo Finance Watchlist RSS**：按你的自选股池精准抓取最新英文新闻。
  - **Google News RSS（美国节点可用）**：自动追踪美国国防部合同榜（`defense.gov` / `war.gov`）及子公司别名（如 `DZYNE Technologies` → `ONDS`、`Steyr Motors` → `RCAT`、`BlueHalo` → `AVAV`）。
  - **盘前/盘中价格异动检测**：自动标记涨跌幅超过阈值（默认 5%）的自选股。
- **双运行模式**：
  - `--mode daily`（每日定时日报）：工作日北京时间 **16:50** 与 **20:30** 各推一次全盘汇总。
  - `--mode monitor`（盘前实时监控）：工作日北京时间 **16:00–22:45** 每 15 分钟轮询一次，**仅在发现未推送过的 P1–P2 重磅催化或价格异动时才发消息**，无新消息不打扰。
- **OpenAI 兼容 LLM 利多/利空研判（强烈推荐）**：只需配置 `LLM_BASE_URL`、`LLM_API_KEY`、`LLM_MODEL`（兼容 OpenAI、DeepSeek、Gemini 等任何 OpenAI 格式接口），无论日报还是盘前实时监控，都会自动输出：
  - `🟢 重大利多` / `🔴 重大利空` / `🟡 多空交织` / `⚪ 中性` 标签
  - 自动识别关联美股代码 + 中文精准标题 + 一句话交易逻辑（区分 IDIQ 框架上限与确定订单、重点标注增发稀释与撤回指引风险）
  - 未配置 `LLM_API_KEY` 或接口超时时自动降级为原始英文快讯，绝不漏推。

---

## 5 分钟部署到 GitHub Actions

### 第 1 步：创建自己的 GitHub 仓库并上传代码
在 GitHub 新建一个私有仓库（例如 `us-stock-news-radar`），将本目录作为根目录推送上去：

```bash
cd us-stock-news-radar
git init
git add .
git commit -m "Initial commit: US stock news radar"
git branch -M main
git remote add origin https://github.com/<你的用户名>/us-stock-news-radar.git
git push -u origin main
```

### 第 2 步：获取群机器人 Webhook
任选其一（支持同时配置多个）：
- **飞书**：群设置 → 群机器人 → 添加「自定义机器人」→ 复制 Webhook 地址（如开启「签名校验」，同时保存 Secret）。
- **钉钉**：群设置 → 机器人 → 添加「自定义」机器人 → 复制 Webhook 地址（如选「加签」，保存 Secret）。
- **企业微信**：群聊右上角 → 添加群机器人 → 复制 Webhook 地址。

### 第 3 步：在 GitHub 仓库配置 Secrets
打开你的 GitHub 仓库页面：**Settings → Secrets and variables → Actions → New repository secret**，按需添加：

| Secret 名称 | 必填 | 说明 |
| :--- | :--- | :--- |
| `FEISHU_WEBHOOK_URL` | 选填 | 飞书机器人 Webhook URL |
| `FEISHU_SECRET` | 选填 | 飞书签名校验密钥（未开启可不填） |
| `DINGTALK_WEBHOOK_URL` | 选填 | 钉钉机器人 Webhook URL |
| `DINGTALK_SECRET` | 选填 | 钉钉加签密钥（未开启可不填） |
| `WECOM_WEBHOOK_URL` | 选填 | 企业微信机器人 Webhook URL |
| `SEC_USER_AGENT` | 建议填 | SEC 规范要求格式：`MyRadar/1.0 (your_email@example.com)` |
| `LLM_API_KEY` | 选填 | OpenAI 兼容 API Key，开启逐条利多/利空研判与中文翻译 |
| `LLM_BASE_URL` | 选填 | API 地址（默认 `https://api.openai.com/v1`，如 DeepSeek 填 `https://api.deepseek.com/v1`） |
| `LLM_MODEL` | 选填 | 模型名称（默认 `gpt-4o-mini`，如 `deepseek-chat`） |

### 第 4 步：手动测试运行
进入仓库的 **Actions** 标签页：
1. 点击左侧 **Daily US Stock News Brief** → 右侧 **Run workflow** → 立即运行一次，几秒后你的群里就会收到第一份美股情报日报。
2. 之后无需任何操作，GitHub Actions 会按设定时间自动运行（使用 `actions/cache` 自动保存已读记录，7 天滚动去重）。

---

## 自定义自选股与关键词

直接编辑 `config/watchlist.yaml` 并 `git push` 即可生效：
- 在 `watchlist` 下增删股票代码，并在 `aliases` 中填入其**子公司、核心产品、并购标的名称**（非常重要，很多合同新闻只写子公司名）。
- 修改 `premarket_move_threshold_pct` 可调整盘前/盘中涨跌幅异动提醒阈值。

---

## 本地调试命令

```bash
pip install -r requirements.txt
set PYTHONPATH=src
python -m us_stock_news_radar.cli --mode daily --dry-run
python -m us_stock_news_radar.cli --mode monitor --dry-run
```
