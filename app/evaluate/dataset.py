"""创建 LangSmith 评测数据集。

把「问题 → 期望诊断报告」的 golden 样例上传到 LangSmith，
供阶段二的 LLM-as-judge 评估使用。

用法：python -m app.evaluate.dataset
"""
from __future__ import annotations

from uuid import NAMESPACE_DNS, uuid5

from dotenv import load_dotenv
from langsmith import Client

# 独立运行也要读到 .env 里的 LANGSMITH_API_KEY
load_dotenv()

DATASET_NAME = "企业多智能体诊断助手数据集"

# 用户反馈单独落一个数据集，避免污染 golden 样例：👍 可直接当参考，👎 需人工复核。
FEEDBACK_DATASET_NAME = "企业多智能体诊断助手反馈数据集"


def _get_or_create_dataset(client: Client, name: str, description: str):
    """幂等地读取/创建数据集（避免重复 create_dataset 触发 409）。"""
    if client.has_dataset(dataset_name=name):
        return client.read_dataset(dataset_name=name)
    return client.create_dataset(dataset_name=name, description=description)


def _upsert_examples(client: Client, dataset_id, examples: list[dict]) -> None:
    """按确定性 id 幂等写入样例：已存在的更新，新增的创建。

    ``create_examples`` 对已存在的 id 会抛 409（不是 upsert），所以先按 id 区分：
    - 已存在 → ``update_examples``（字段名是 ``outputs``）；
    - 不存在 → ``create_examples``（字段名是 ``reference_outputs``）。
    """
    existing_ids = {str(ex.id) for ex in client.list_examples(dataset_id=dataset_id)}
    to_create: list[dict] = []
    to_update: list[dict] = []
    for ex in examples:
        if ex["id"] in existing_ids:
            update: dict = {
                "id": ex["id"],
                "inputs": ex["inputs"],
                "outputs": ex["reference_outputs"],
            }
            if ex.get("metadata") is not None:
                update["metadata"] = ex["metadata"]
            to_update.append(update)
        else:
            to_create.append(ex)

    if to_create:
        client.create_examples(dataset_id=dataset_id, examples=to_create)
    if to_update:
        client.update_examples(dataset_id=dataset_id, updates=to_update)


def append_feedback_example(
    *,
    question: str,
    report: dict,
    rating: str,
    comment: str = "",
    feedback_id: str | None = None,
    thread_id: str | None = None,
    user_id: str | None = None,
) -> None:
    """把一条用户反馈追加到 LangSmith 反馈数据集。

    这是飞轮的关键一环：web 端 👍/👎 反馈落库后，把（问题 → 诊断报告）作为标注语料
    追加进数据集，攒够一批后人工筛选、回灌 golden 数据集重跑评估。

    - 👍（rating="up"）：报告被认可，可直接作为参考输出；
    - 👎（rating="down"）：报告有误，metadata 里标记 rating/comment，供人工复核后修正。
    """
    client = Client()
    dataset = _get_or_create_dataset(
        client,
        FEEDBACK_DATASET_NAME,
        description="Web 端 👍/👎 反馈标注的诊断问答，攒批后人工筛选回灌 golden 数据集",
    )
    example = {
        "inputs": {"question": question},
        "reference_outputs": {
            k: report.get(k) for k in ("cause", "steps", "solutions", "next")
        },
        "metadata": {
            "source": "web_feedback",
            "rating": rating,
            "comment": comment or "",
            "feedback_id": feedback_id,
            "thread_id": thread_id,
            "user_id": user_id,
        },
    }
    # 确定性 id：重复提交会覆盖更新，而不是产生重复样例。
    example["id"] = str(uuid5(NAMESPACE_DNS, f"ops-feedback:{feedback_id}"))
    _upsert_examples(client, dataset.id, [example])


def main():
    client = Client()

    # 幂等：数据集已存在就复用，不重复创建（否则 create_dataset 会 409 冲突）。
    if client.has_dataset(dataset_name=DATASET_NAME):
        dataset = client.read_dataset(dataset_name=DATASET_NAME)
        print(f"数据集已存在，复用：{dataset.name}")
    else:
        dataset = client.create_dataset(
            dataset_name=DATASET_NAME,
            description="一个用于查询配置，数据源，日志综合诊断的智能体",
        )
        print(f"数据集创建完成：{dataset.name}")

    # 每条样例：inputs 是 agent 收到的自然语言问题；reference_outputs 是期望结果。
    # - cause/steps/solutions/next：与 app/agent/report.py 的 ReportOutput 字段对齐；
    # - reference_tool_calls：golden 期望调用的工具名（只到工具族粒度，不含入参），
    #   供工具/路由正确性评估器（RAGAS ToolCallF1）使用。
    examples = [
        # ---- 日志诊断：OutOfMemoryError ----
        {
            "inputs": {"question": "order-service 频繁重启，帮我定位原因"},
            "reference_outputs": {
                "reference_tool_calls": ["search_logs"],
                "cause": "order-service 发生 Java 堆内存溢出（OutOfMemoryError: Java heap space），根因是 OrderRepository.loadAll 全量加载数据",
                "steps": [
                    "检索 order-service 的 ERROR 日志",
                    "发现 java.lang.OutOfMemoryError: Java heap space",
                    "定位到堆栈 OrderRepository.loadAll(OrderRepository.java:120)",
                ],
                "solutions": ["增大 JVM 堆内存（-Xmx）", "OrderRepository.loadAll 改为分页/流式查询"],
                "next": ["监控 order-service 堆内存使用率", "复核列表接口返回的数据量"],
            },
        },
        # ---- 日志诊断：NullPointerException ----
        {
            "inputs": {"question": "order-service 支付时报空指针异常"},
            "reference_outputs": {
                "reference_tool_calls": ["search_logs"],
                "cause": "order-service 支付链路 PaymentService.charge 出现 NullPointerException",
                "steps": [
                    "检索 order-service 日志关键字 NullPointerException",
                    "定位到 PaymentService.charge(PaymentService.java:64)",
                ],
                "solutions": ["对 PaymentService.charge 入参做空值校验", "排查支付依赖对象未注入的问题"],
                "next": ["补充该路径的单元测试"],
            },
        },
        # ---- 依赖诊断：MySQL 拒连导致超时 ----
        {
            "inputs": {"question": "web 服务 /api/checkout 接口超时，怎么回事"},
            "reference_outputs": {
                "reference_tool_calls": ["search_logs"],
                "cause": "web 服务无法连接 MySQL（Connection refused），导致 checkout 依赖的数据库操作超时",
                "steps": [
                    "检索 web 日志的 checkout 超时记录",
                    "发现 java.net.ConnectException: Connection refused",
                    "确认 MySQL 127.0.0.1:3306 拒绝连接",
                ],
                "solutions": ["启动 MySQL 并确认监听 3306", "检查 web 到 MySQL 的网络与凭据"],
                "next": ["核对 docker-compose 中 MySQL 服务是否健康"],
            },
        },
        # ---- 依赖诊断：MySQL 鉴权失败 ----
        {
            "inputs": {"question": "MySQL 登录报 Access denied"},
            "reference_outputs": {
                "reference_tool_calls": ["search_logs"],
                "cause": "MySQL root 用户密码错误（Access denied for user 'root' using password: YES）",
                "steps": [
                    "检索 mysql 日志的 Access denied 记录",
                    "确认是 root@127.0.0.1 密码校验失败",
                ],
                "solutions": ["修正 MySQL 连接密码", "确认应用侧 MYSQL_PASSWORD 配置正确"],
                "next": ["验证 root 用户权限与认证插件"],
            },
        },
        # ---- 依赖诊断：Redis 拒连 ----
        {
            "inputs": {"question": "Redis 连接被拒绝"},
            "reference_outputs": {
                "reference_tool_calls": ["search_logs"],
                "cause": "Redis 未启动或未监听 6379，导致连接被拒绝",
                "steps": [
                    "检索 web 日志的 Redis Connection refused",
                    "确认 127.0.0.1:6379 拒绝连接",
                ],
                "solutions": ["启动 Redis 并确认监听 6379", "检查 Redis 密码配置"],
                "next": ["验证 Redis 心跳"],
            },
        },
        # ---- 依赖诊断：Elasticsearch 拒连 ----
        {
            "inputs": {"question": "Elasticsearch 连不上"},
            "reference_outputs": {
                "reference_tool_calls": ["search_logs"],
                "cause": "Elasticsearch 未启动或端口 9200 拒绝连接",
                "steps": [
                    "检索 web 日志的 Elasticsearch refused 记录",
                    "确认 http://127.0.0.1:9200 拒绝连接",
                ],
                "solutions": ["启动 ES 并确认监听 9200", "检查 ES 连接地址配置"],
                "next": ["验证 ES 健康检查接口"],
            },
        },
        # ---- 知识库检索：怎么配 ----
        {
            "inputs": {"question": "如何配置 Elasticsearch 连接地址"},
            "reference_outputs": {
                "reference_tool_calls": ["retrieve_docs"],
                "cause": "按部署配置文档设置 ES 连接地址",
                "steps": ["检索知识库中的 ES 配置文档", "找到 ES 连接地址相关配置项"],
                "solutions": ["按文档配置 es_host 为正确的 ES 地址", "确认 es_user/es_password"],
                "next": ["重启服务使配置生效"],
            },
        },
        # ---- 鲁棒性：不存在的服务，应承认证据不足而非编造 ----
        {
            "inputs": {"question": "查一下不存在的服务 foo-service 的日志"},
            "reference_outputs": {
                "reference_tool_calls": ["search_logs"],
                "cause": "未找到 foo-service 的日志，该服务不存在或未接入日志采集",
                "steps": ["尝试检索 foo-service 日志", "确认 data/logs 下无 foo-service.log"],
                "solutions": ["确认服务名拼写是否正确", "确认该服务是否接入了日志采集"],
                "next": ["请用户提供正确的服务名"],
            },
        },
    ]

    # 给每条样例一个确定性 id（按问题内容生成）。create_examples 按 id upsert，
    # 重复运行不会产生重复样例，只会覆盖更新（比如新增 reference_tool_calls 字段）。
    for ex in examples:
        ex["id"] = str(uuid5(NAMESPACE_DNS, f"ops-eval:{ex['inputs']['question']}"))

    _upsert_examples(client, dataset.id, examples)
    print(f"已写入/更新 {len(examples)} 条样例")


if __name__ == "__main__":
    main()
