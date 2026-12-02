# 部署与配置说明

## 目录约定

- 知识库文档：`data/docs/`（Markdown / PDF / Word）
- 服务日志：`data/logs/{service}.log`
- 向量库：`data/vector_store/`

## 日志格式约定

每行形如：`YYYY-MM-DD HH:MM:SS [LEVEL] 消息内容`；不带时间戳的行视为上一条的续行（如异常堆栈）。

## 数据源连接

- MySQL：host 127.0.0.1 / port 3306 / database ops
- Redis：host 127.0.0.1 / port 6379 / db 0
- Elasticsearch：http://127.0.0.1:9200

## Docker Compose

`docker-compose.yml` 定义了 app / mysql / redis / elasticsearch 等服务，app 依赖其余三者。

## Elasticsearch 连接地址配置

在应用 `.env` 中设置：
- ES_HOST：Elasticsearch 地址，如 http://127.0.0.1:9200
- ES_USER / ES_PASSWORD：可选，开启认证时填写
