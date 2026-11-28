# 服务拓扑与依赖

本文档描述 ops 平台的微服务拓扑、端口与依赖关系，供故障诊断时定位影响面。

## 服务清单

| 服务 | 端口 | 职责 | 依赖 |
| --- | --- | --- | --- |
| web | 8080 | 对外 API 网关、订单/结算页面 | mysql、redis、elasticsearch |
| order-service | 8081 | 订单创建/查询/支付 | mysql、redis |
| mysql | 3306 | 主数据库（库名 ops） | 无 |
| redis | 6379 | 缓存与分布式锁 | 无 |
| elasticsearch | 9200 | 订单检索索引 | 无 |

## 关键调用链

1. 用户请求 `GET /api/orders` -> web(8080)
2. web 先查 redis 缓存（键 `order:{id}`）
3. 缓存未命中 -> 查询 mysql 表 `orders`
4. 订单检索 -> elasticsearch 索引 `orders`

## 健康检查

- web: `GET http://127.0.0.1:8080/health`
- order-service: `GET http://127.0.0.1:8081/health`
- mysql: `mysqladmin ping -h127.0.0.1 -P3306`
- redis: `redis-cli -h 127.0.0.1 ping`
- elasticsearch: `GET http://127.0.0.1:9200/_cluster/health`

## 已知依赖约束

- web 启动前必须保证 mysql / redis / elasticsearch 已就绪，否则首次请求会连接失败。
- 若 mysql 连接被拒（connection refused），web 会在日志中输出 `Connection to MySQL 127.0.0.1:3306 refused`。
