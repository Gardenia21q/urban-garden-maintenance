# 城市园林绿化智慧养护系统

本目录采用 Python 3.14.3、Flask 的服务端 HTML 渲染、SQLAlchemy 2.0、PyMySQL 和 Alembic。环境依赖由 uv 管理。`pyproject.toml` 描述直接依赖，`uv.lock` 固定实际解析的版本。

## 安装与环境检查

在本目录打开 PowerShell，安装 uv 并使用下列命令。若本机已有 Python 3.14.3，uv 可以直接复用。

~~~powershell
uv python install 3.14.3
uv sync --locked
uv run --locked python scripts/check_environment.py
~~~

uv 在本目录创建隔离的 `.venv`。检查命令显示 Python 和项目依赖版本，并验证 HTML 模板能正确渲染和转义。

## 启动系统

~~~powershell
uv run --locked --env-file .env flask --app garden_app run --host 127.0.0.1 --port 8000
~~~

打开 [应用首页](http://127.0.0.1:8000/) 或 [健康检查](http://127.0.0.1:8000/health)。`/health` 检查应用进程是否响应，无需导入数据库。默认使用验收配置。如需修改模板时自动重新读取，可设置 PowerShell 环境变量 `$env:GARDEN_ENV = 'development'` 后再启动。两种配置均不启用调试器。

运行应用骨架的测试：

~~~powershell
uv run --locked python -m unittest discover -s tests -v
~~~

## 验证 MySQL 连接

本机集成测试使用专用的临时 MySQL 实例，需能访问本机回环地址且 PATH 上有 MySQL 工具。运行测试不会读取当前开发库：

~~~powershell
uv run --locked python -m tests.run_mysql
~~~

测试入口为每轮生成不同的临时实例、连接凭据和附件目录。运行结束即关闭实例并清理，日志只使用合成数据。

附件目录可通过 `GARDEN_ATTACHMENT_DIR` 指定，默认使用 Flask 实例目录下的 `attachments`，部署时由应用账号独占并纳入备份。运行 `python -m flask --app garden_app purge-staged-attachments` 清理保留超过 24 小时的未绑定上传。

部署时设置 `GARDEN_DISTRICT_NAME` 为城区的档案登记名称，重启应用后生效。机构人员的绿地档案列表和详情均按此名称校验。未配置时机构查询返回 503，提醒管理员补齐部署配置。

可运行 `python -m flask --app garden_app scan-work-order-notices` 生成到期的督办和未接单提醒。同一工单重复扫描不会重复生成通知。

植保重复用药提示的默认回查窗口为 7 天，可通过 `GARDEN_REPEAT_PESTICIDE_DAYS` 调整。配置变化用于新的防治记录，已保存的提示保留当时窗口。

灌溉建议使用课程演示阈值。可设置 `GARDEN_IRRIGATION_SOIL_PCT`（默认 30）及 `GARDEN_IRRIGATION_RAIN_MM`（默认 5）。手工和合成输入使用同一计算，新建议各自保存实际阈值。

履约提醒提前量为 `GARDEN_FULFILLMENT_LEAD_DAYS`，默认 7 个自然日。运行 `python -m flask --app garden_app scan-fulfillment-reminders` 扫描当前期次，公众登录后在首页进入本人履约提醒。

使用 MySQL 8.0.44 和专用开发测试账号。复制配置示例并在本地填写凭据，账号仅需能建立连接并执行环境探测：

~~~powershell
Copy-Item .env.example .env
uv run --locked --env-file .env python scripts/check_environment.py --check-mysql
~~~

检查通过时会报告服务器版本、`SELECT 1`、会话隔离级别和字符集。连接检查无需提前导入项目数据库，且不执行建库或迁移。开发用 `.env` 和虚拟环境已加入忽略规则。

## 首次初始化数据库与演示数据

新建或接续基线库前，请确认 `.env` 指向目标实例，并使用获授权的数据库维护账号：

~~~powershell
uv run --locked --env-file .env python -m garden_app.baseline
uv run --locked --env-file .env alembic upgrade head
~~~

初始化入口只在目标库为空时导入 [基线 SQL](sql/01_schema.sql)。已有表时逐项核对结构和角色字典，匹配后记录 `0001_baseline`，保留既有记录。建表中断或发现结构差异时，先核对缺失对象和备份。原脚本包含触发器，维护账号须符合实例的二进制日志与触发器创建权限要求。基线版本不提供删库回退，需使用已有备份恢复。

迁移后可通过交互式命令首次创建系统管理员，之后通过受保护的账号管理接口开通后台账号：

~~~powershell
uv run --locked --env-file .env flask --app garden_app bootstrap-admin
~~~

如需七角色演示，在迁移后仍为空的专用演示库运行下列命令代替 `bootstrap-admin`。命令交互设置演示密码，并生成 `demo_institution` 等合成账号。以 `demo_institution` 登录后，进入首页的「业务操作工作台」。

~~~powershell
uv run --locked --env-file .env flask --app garden_app seed-demo
~~~
