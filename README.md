# ops-agent · 企业知识 + 运维诊断多智能体助手

面向团队内部的**知识库问答 + 运维故障诊断**智能助手。相比普通 RAG 只能「检索文档」，
本项目用多智能体编排把 **文档检索、日志/配置诊断、数据源查询、报告生成、长期记忆** 串成一条链路，
用自然语言完成「订单服务最近为什么超时？」「MySQL 里有哪些表？」这类复合问题。

## 能力一览

| 能力 | 说明 | 核心模块 |
| --- | --- | --- |
| 知识库问答 | 从 Markdown / PDF / Word 检索并回答，标注来源 | `app/rag/` |
| 故障诊断 | 查日志、读 Docker Compose、探端口/依赖/环境变量 | `app/tools/` + `app/prompts/` |
| 数据源查询 | 查 MySQL 表结构、Redis 键、ES 索引与文档（只读） | `app/tools/` |
| 长期记忆 | 按用户隔离，自动抽取/召回/纠错/删除可复用经验 | `app/agent/memory.py` |
| 报告生成 | 输出 cause / steps / solutions / next 结构化诊断报告 | `app/agent/report.py` |
| 评估 | LangSmith + LLM-as-judge + RAGAS 评估正确性/幻觉/路由 | `app/evaluate/` |

## 架构

```
用户提问（Web /chat 或 CLI）
  ↓
DeepAgent 总编排器 (create_deep_agent)
  ├─ 记忆工具 recall/save/extract/update/delete (按 user_id 隔离)
  ├─ 上下文压缩 SummarizationMiddleware（触发阈值 48k tokens）
  └─ 并行派发 task 给三个子 Agent
       ├─ knowledge   知识库检索 → retrieve_docs
       ├─ diagnosis   日志/配置/依赖 → search_logs / error_summary / read_compose / check_port / check_dependency_status
       └─ data_source MySQL/Redis/ES → list_tables / query_readonly / get_key / list_indices / ...
  ↓
工具层 (app/tools/)  → 真实连 MySQL / Redis / Elasticsearch / Chroma / 本地日志与 compose
  ↓
结构化诊断报告 {cause, steps, solutions, next}
```

- **编排**：`app/main.py` 的 `build_agent()`，用 `deepagents.create_deep_agent` 装配主 Agent + 3 个子 Agent。
- **状态**：会话用 `SqliteSaver`（`data/checkpoints.sqlite`），长期记忆用 `SqliteStore`（`data/store.sqlite`，带语义索引 + 30 天 TTL）。
- **检索**：稠密向量（bge-m3）+ 关键词（BM25）混合检索，RRF 融合，再用 bge-reranker-v2-m3 重排序。
- **后端文件**：`FilesystemBackend` 落盘摘要与 offload 文件（`app/conversation_history/`）。

## 目录结构

```
ops-agent/
├── app/
│   ├── agent/            # 报告模型 (report.py) + 长期记忆 (memory.py)
│   ├── rag/              # loader / splitter / vector_store / retriever / reranker / ingest
│   ├── tools/            # Function Calling 工具（日志/配置/MySQL/Redis/ES）
│   ├── prompts/          # 各角色提示词（编排器/诊断/数据源/RAG/报告）
│   ├── skills/           # DeepAgent Skills（api-timeout-detection 等）
│   ├── evaluate/         # LangSmith + RAGAS 评估（dataset / evaluate / ragas_eval / evidence）
│   ├── static/           # Web 聊天前端 (index.html)
│   ├── config.py         # 配置（pydantic-settings，读 .env）
│   ├── logging_config.py # 日志初始化（滚动文件 + 密钥打码）
│   ├── lifecycle.py      # 会话/offload 过期清理
│   ├── llm.py            # LLM 客户端工厂（DeepSeek，OpenAI 兼容）
│   ├── callbacks.py      # 工具调用日志回调
│   ├── main.py           # CLI 入口 + build_agent / invoke_agent
│   └── server.py         # FastAPI Web 入口（/chat）
├── data/
│   ├── docs/             # 知识库文档（放 Markdown/PDF/Word）
│   └── logs/             # 诊断用的样例日志（{service}.log）
├── tests/                # pytest 用例
├── docker-compose.yml    # app + Chroma + MySQL + Redis + Elasticsearch
├── Dockerfile
├── requirements.txt
├── .env.example
└── README.md
```

## 快速开始

> 依赖 Python 3.11。所有命令在**项目根目录**执行（代码内部用 `from app.xxx import ...`）。

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置环境变量

```bash
cp .env.example .env
```

编辑 `.env`，至少填：`DEEPSEEK_API_KEY`、`EMBEDDING_API_KEY`，以及 MySQL / Redis / ES 的连接信息。
完整变量见下方 [配置说明](#配置说明)。

### 3. 导入知识库（可选，做知识库问答前执行）

把 Markdown / PDF / Word 放进 `data/docs/`，然后：

```bash
python -m app.rag.ingest                       # 全量入库 docs_dir 下所有文档
python -m app.rag.ingest data/docs/foo.md ...  # 只入库指定路径的文件（手动增量）
```

它分块、向量化后写入 `data/vector_store/`。也可以在 Web 界面「文档」按钮里上传 .md/.pdf/.docx，
或对改动过的旧文档指定源路径点「更新知识库」做手动增量。不导入也能用日志/数据源诊断，只是 `knowledge` 子 Agent 无料可查。

### 4. 启动

**Web 方式（推荐）** —— 启动 FastAPI 服务并打开聊天页面：

```bash
python -m app.server          # 默认 127.0.0.1:8000，浏览器访问 http://127.0.0.1:8000
```

**CLI 方式** —— 交互式问答，`user_id` 用于记忆隔离：

```bash
python -m app.main <user_id>   # 省略则取 OPS_USER_ID 或 default
```

### 5. 测试

```bash
pytest
```

## 配置说明

所有配置集中在 `app/config.py` 的 `Settings`，通过 `.env` 读取（字段名 ↔ 环境变量名大小写不敏感一一对应）。

### LLM

| 环境变量 | 字段 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `LLM_PROVIDER` | `llm_provider` | `openai` | 提供商（当前走 OpenAI 兼容接口） |
| `DEEPSEEK_API_KEY` | `openai_api_key` | 空 | 实际密钥走 DeepSeek |
| `LLM_MODEL` | `llm_model` | `deepseek-chat` | 模型名 |
| `LLM_BASE_URL` | `llm_base_url` | `https://api.deepseek.com/v1` | 兼容端点 |

### Embeddings / 重排序

| 环境变量 | 字段 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `EMBEDDINGS_MODEL_NAME` | `embeddings_model_name` | `BAAI/bge-m3` | 向量模型 |
| `EMBEDDINGS_BASE_URL` | `embeddings_base_url` | `https://api.siliconflow.cn/v1` | 向量/重排端点 |
| `EMBEDDING_API_KEY` | `embeddings_api_key` | 空 | 向量/重排密钥 |
| `RERANK_MODEL_NAME` | `rerank_model_name` | `BAAI/bge-reranker-v2-m3` | 重排模型 |

### 向量库 / 数据源 / 日志

| 环境变量 | 字段 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `VECTOR_DB_TYPE` | `vector_db_type` | `chroma` | 向量库类型 |
| `CHROMA_PERSIST_DIR` | `chroma_persist_dir` | `./data/vector_store` | 持久化目录 |
| `MYSQL_HOST` / `MYSQL_PORT` | `mysql_host` / `mysql_port` | `127.0.0.1` / `3306` | MySQL |
| `MYSQL_USER` / `MYSQL_PASSWORD` | `mysql_user` / `mysql_password` | `root` / 空 | MySQL |
| `MYSQL_DATABASE` | `mysql_database` | 空 | MySQL 库名 |
| `REDIS_HOST` / `REDIS_PORT` | `redis_host` / `redis_port` | `127.0.0.1` / `6379` | Redis |
| `REDIS_PASSWORD` / `REDIS_DB` | `redis_password` / `redis_db` | 空 / `0` | Redis |
| `ES_HOST` | `es_host` | `http://127.0.0.1:9200` | Elasticsearch |
| `ES_USER` / `ES_PASSWORD` | `es_user` / `es_password` | 空 / 空 | ES 可选 basic_auth |
| `LOG_LEVEL` | `log_level` | `INFO` | 应用日志级别 |
| `LOG_DIR` | `log_dir` | `./data/logs` | 诊断 Agent 读的样例日志 |
| `APP_LOG_DIR` | `app_log_dir` | `./logs` | 应用自身日志输出 |
| `DOCKER_COMPOSE_FILE` | `docker_compose_file` | `./docker-compose.yml` | 默认 compose 路径 |
| `DOCS_DIR` | `docs_dir` | `./data/docs` | 知识库文档目录 |
| `BACKEND_ROOT_DIR` | `backend_root_dir` | `./app` | FilesystemBackend 根目录 |

### LangSmith 链路追踪

| 环境变量 | 说明 |
| --- | --- |
| `LANGSMITH_TRACING` | `true`/`false` 是否开启追踪 |
| `LANGSMITH_API_KEY` | LangSmith API Key |
| `LANGSMITH_PROJECT` | 项目名 |
| `LANGSMITH_ENDPOINT` | LangSmith 端点 |

## 使用方式

### Web 界面

浏览器打开 `http://127.0.0.1:8000`，直接提问即可。前端会用 `crypto.randomUUID` 生成 `thread_id` 维持会话，
返回结构化报告渲染成卡片（原因 / 步骤 / 方案 / 建议）。

### HTTP API

`POST /chat`，请求体：

```json
{
  "question": "订单服务最近为什么超时？",
  "thread_id": "会话ID（可选，默认 default）"
}
```

> `user_id` 不再由客户端传入，而是服务端根据 `X-API-Key` 推导（见下方「安全注意事项」）。

响应：

```json
{
  "thread_id": "default",
  "report_id": "本次诊断落库后的 id",
  "report": {
    "cause": "故障原因",
    "steps": ["排查步骤"],
    "solutions": ["解决方案"],
    "next": ["下一步建议"]
  }
}
```

### 历史与反馈

诊断报告现在会落库（`data/reports.sqlite`），刷新/重启后仍可查：

| 接口 | 说明 |
| --- | --- |
| `GET /api/history?limit=50` | 当前用户的历史诊断列表（倒序，不含 evidence） |
| `GET /api/history/{report_id}` | 单条报告完整内容（含 evidence 与反馈，仅限本人） |
| `POST /api/feedback` | 提交 👍/👎 反馈（`{"report_id","rating":"up|down","comment"}`，仅限本人报告） |

反馈会落库并追加到 LangSmith 反馈数据集（`企业多智能体诊断助手反馈数据集`），攒够一批后人工筛选、回灌 golden 数据集重跑评估。

### 知识库文档管理

上传新文档会自动入库；改动过的旧文档，手动指定源路径做增量重入（不再自动按 mtime 扫描）：

| 接口 | 说明 |
| --- | --- |
| `POST /api/docs` | 上传文档（multipart `file` 字段，支持 .md/.pdf/.docx），落盘并入库 |
| `GET /api/docs` | 列出文档（含 `source` 源路径，供「更新」时复制） |
| `DELETE /api/docs/{filename}` | 删除文档并清除其全部向量片段 |
| `POST /api/docs/ingest` | 手动增量：`{"paths": ["data/docs/foo.md", ...]}`，只入库指定路径 |

增量策略：用户指定「新文件 / 改动过的源路径」，按稳定 id（来源文件 + 片内序号）覆盖旧片段，其余文件不动。

### CLI

```bash
python -m app.main <user_id>
```

输入问题回车即可，`exit`/`quit`/`q` 退出。

## 工具清单

工具用 `@tool` 装饰，挂在对应子 Agent 上（`app/tools/__init__.py` 分组注册）。

| 分组 | 工具 | 作用 |
| --- | --- | --- |
| 日志 | `search_logs` | 按服务名 + 关键字/级别/时间窗检索日志 |
| 日志 | `error_summary` | 时间窗内 ERROR 统计（Top 签名 + 堆栈线索） |
| 配置 | `read_compose` | 读取 Docker Compose 的服务/端口/依赖/卷/环境变量 |
| 配置 | `check_port` | TCP 探测端口是否监听 |
| 配置 | `check_dependency_status` | 检查某服务的依赖（MySQL/Redis/ES）是否可用 |
| MySQL | `list_tables` / `describe_table` | 列库中表 / 查看表结构 |
| MySQL | `query_readonly` | 执行只读 SQL（仅 SELECT/SHOW/DESCRIBE/EXPLAIN，禁多语句） |
| Redis | `get_key` | 读键值 + 类型 + TTL |
| Redis | `scan_keys` | 按模式扫描键 |
| Redis | `get_info` | 读 Redis INFO |
| ES | `list_indices` / `get_mapping` | 列索引 / 查映射 |
| ES | `search_docs` | 在索引中检索文档 |
| 记忆 | `recall_memory` / `save_memory` | 召回 / 保存长期记忆 |
| 记忆 | `extract_memories` | 从报告批量抽取记忆落库 |
| 记忆 | `update_memory` / `delete_memory` | 纠正 / 删除记忆 |

## 子 Agent 编排

| 子 Agent | 提示词 | 工具 | 触发场景 |
| --- | --- | --- | --- |
| `knowledge` | `RAG_SYSTEM` | `retrieve_docs` | 怎么配 / 是什么 / 如何 |
| `diagnosis` | `DIAGNOSIS_SYSTEM` | 日志 + 配置工具 | 报错 / 超时 / 端口 / 依赖 / 启动失败 |
| `data_source` | `DATA_SOURCE_SYSTEM` | MySQL + Redis + ES 工具 | 查表 / 查键 / 查索引 |

主编排器（`MAIN_AGENT_SYSTEM`）负责拆题、并行派发、综合证据、输出报告，并强制「结论要有据可依、不编造」。

## 评估系统

用 LangSmith 数据集 + LLM-as-judge + RAGAS 评估诊断质量：

```bash
python -m app.evaluate.dataset    # 首次：创建数据集 + 样例
python -m app.evaluate.evaluate   # 跑评估（结果在 LangSmith 网页查看）
python -m app.evaluate.ragas_eval # 单独评估 RAG 检索质量
```

| 评估器 | 指标 | 说明 |
| --- | --- | --- |
| correctness | LLM-as-judge | 报告 vs golden 参考 |
| faithfulness | RAGAS Faithfulness | 报告结论是否被真实工具证据支撑（幻觉检测） |
| tool_routing | RAGAS ToolCallF1 | 该查日志时有没有误去查 MySQL |

## Docker 部署

```bash
docker compose up -d
```

`docker-compose.yml` 编排：`app` + `chroma` + `mysql` + `redis` + `elasticsearch`。
`app` 服务通过 `env_file: .env` 读配置，依赖四个中间件。

> 注意：`Dockerfile` 的默认 `CMD` 目前是 `python -m app.main`（交互式 CLI）。要用容器跑 Web 服务，
> 需把 `CMD` 改为 `["python", "-m", "app.server"]`（或 `uvicorn app.server:app --host 0.0.0.0 --port 8000`），
> 并在 compose 里放开 `app` 的 `ports: ["8000:8000"]`。

## 日志与维护

- 应用日志输出到 `APP_LOG_DIR/ops-agent.log`，按 10MB 滚动、保留 5 份；`SecretRedactFilter` 会把日志里的密钥/密码打码。
- `lifecycle` 后台线程（`start_maintenance`）定期清理 N 天未活跃的会话 checkpoint 与 offload 文件。
- 样例日志放在 `data/logs/{service}.log`，供 `search_logs` / `error_summary` 读取（与 `APP_LOG_DIR` 刻意分离，避免 Agent 把自己的运行日志当业务日志分析）。

## 技术栈

Python 3.11 · LangChain / LangGraph · deepagents · FastAPI + Uvicorn · ChromaDB ·
BM25 + RRF 混合检索 · SiliconFlow（bge-m3 + bge-reranker）· DeepSeek（OpenAI 兼容）·
PyMySQL / redis-py / elasticsearch · pydantic-settings · LangSmith / RAGAS / openevals

## 安全注意事项（团队部署前）

所有 `/chat`、`/api/*` 接口都要求 `X-API-Key` 请求头，且 **`user_id` 由服务端从 key 推导，不再信任客户端传入**：

- **多用户（推荐）**：`.env` 里配 `WEB_API_KEYS=key_alice:alice,key_bob:bob`，每用户一把独立 key，
  服务端据此推导 `user_id`，记忆/会话/历史/反馈按此身份隔离，A 无法再传 `user_id=B` 越权。
- **单 key 回退**：只配 `WEB_API_KEY` 时，所有请求统一映射到 `default_user`（仅适合单人使用）。

工具层拥有 MySQL / Redis / ES 的只读访问能力，部署到内网团队前建议再对 `/chat` 限流；
对外网或真实多租户场景，可把 `WEB_API_KEYS` 映射进一步换成 JWT 登录（`sub=user_id`）。
