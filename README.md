# 第 6 组 · 基于 AI 智能体的房屋租赁系统

这是「安居租房系统」的软件工程综合实训项目，包含需求定义、需求跟踪、概要设计、数据库设计、六个静态页面原型，以及可运行的 FastAPI 演示版。

## 第一次检查演示

演示版已接入 PostgreSQL，覆盖登录、房源筛选、房源详情和提交看房预约。AI 找房已提供 DeepSeek 接口，模型提取用户输入的筛选条件，随后由后端查询数据库。

### 在 Windows 上启动

1. 安装 Python 3.11 和 PostgreSQL 14，用 pgAdmin 或 `createdb` 创建专用空库 `rent_ai`。
2. 在项目根目录执行以下命令，然后编辑生成的 `.env`，将 `DATABASE_URL` 改为本机数据库连接串。连接串里的密码如含 `@`、`#` 等字符，需要做 URL 编码。

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

3. 初始化数据库并启动应用。首次使用空库时运行 `--create-schema`。如果已经用 pgAdmin 执行过建表脚本，就省略该参数，只导入演示数据。

   ```powershell
   .\.venv\Scripts\python.exe -m app.seed --create-schema
   .\.venv\Scripts\python.exe -m uvicorn app.main:app
   ```

4. 打开 [本机演示站](http://127.0.0.1:8000)，用演示租客账号 `13800000000` 和密码 `123456` 登录。接口说明位于 [本机 OpenAPI 文档](http://127.0.0.1:8000/docs)。

`app/seed.py` 只用于专用演示库。重复导入会保留已有的同号用户和房源。可在 `.env` 配置固定的随机 `SESSION_SECRET`，否则每次重启应用后需要重新登录。

### 检查顺序

1. 先输入错误密码验证提示，再用演示账号登录，应能看到七套房源。
2. 用「滨江区」和「2 室」筛选，分别打开钱塘公寓和滨江雅苑，确认两套详情的房源编号、地址和租金不同。点击「退出登录」可返回登录页。
3. 打开一套可预约房源，选择未占用的日期和时段，填写演示联系电话 `13800000000` 并提交。页面会显示预约编号。同一房源、日期、时段再次提交时，页面会提示该时段已被预约。默认至少提前 24 小时，预约接口从数据库的 `system_parameter.BOOKING_LEAD_HOURS` 参数读取该间隔。
4. 如获准使用真实模型，在 `.env` 填好 `DEEPSEEK_API_KEY` 并重启应用。展开「AI 找房」，输入「滨江区 3000 元以内的两居室」，预期显示识别出的条件和滨江雅苑。没有模型密钥时，普通筛选仍可使用。

### 代码位置

- `app/main.py` 提供页面路由、登录接口、房源接口和 AI 找房入口。
- `app/db.py` 查询 PostgreSQL，`app/seed.py` 初始化演示数据。
- `app/bookings.py` 校验看房时段、执行预约写入，并按数据库约束处理重复预约。
- `app/templates/` 和 `app/static/` 是接通后端的页面，`prototype/` 保留原始界面。

## 项目文档与数据库文件

| 文件 | 用途 |
| --- | --- |
| [第6组-王泳斌-基于AI智能体的房屋租赁系统.docx](第6组-王泳斌-基于AI智能体的房屋租赁系统.docx) | 软件项目需求定义书，说明项目目标、业务流程、功能范围和系统约束。 |
| [第6组_基于AI智能体的房屋租赁系统_需求跟踪矩阵.xlsx](第6组_基于AI智能体的房屋租赁系统_需求跟踪矩阵.xlsx) | 按需求编号记录需求条目及其对应的设计和验证信息。 |
| [第6组_基于AI智能体的房屋租赁系统_概要设计说明书.docx](第6组_基于AI智能体的房屋租赁系统_概要设计说明书.docx) | 说明系统结构、模块职责、业务流程和接口设计。 |
| [第6组_基于AI智能体的房屋租赁系统_数据库表.xls](第6组_基于AI智能体的房屋租赁系统_数据库表.xls) | 数据字典，查阅各表的字段、数据类型、键和业务含义。 |
| [第6组_基于AI智能体的房屋租赁系统_数据库.sql](第6组_基于AI智能体的房屋租赁系统_数据库.sql) | PostgreSQL 14 建表脚本，定义 11 张表、约束、外键、索引和注释。 |
| [rent_ai.dm1](rent_ai.dm1) | ER/Studio 数据模型，打开后可以查看实体、字段和表之间的关系。 |

## 页面原型

下载项目后，用浏览器打开 [prototype/login.html](prototype/login.html) 或直接打开下表中的页面。保留 `prototype/` 的目录结构，页面之间通过相对链接跳转。

| 文件 | 展示内容 |
| --- | --- |
| [prototype/login.html](prototype/login.html) | 用户登录表单。 |
| [prototype/houses.html](prototype/houses.html) | 房源列表、筛选条件和 AI 推荐提示。 |
| [prototype/detail.html](prototype/detail.html) | 房源信息、图片、收藏、看房预约和签约入口。 |
| [prototype/contract.html](prototype/contract.html) | 合同概要、条款、AI 风险提示和签署操作。 |
| [prototype/bill.html](prototype/bill.html) | 租金账单、押金说明、支付入口和支付流水。 |
| [prototype/admin.html](prototype/admin.html) | 房源审核、系统参数和公告管理。 |
| [prototype/style.css](prototype/style.css) | 各原型页面共用的布局和样式。 |

## 阅读与使用

1. 先看需求定义书和需求跟踪矩阵，了解业务范围并按编号查找需求。
2. 打开页面原型查看业务入口，再在概要设计说明书中查找对应的模块和接口。
3. 用数据字典查字段，用 ER/Studio 查看表关系。如需执行 SQL，请使用空白测试数据库。该脚本会删除并重建同名表。

本地的 `_build/` 保存文档生成、原型截图和数据库建模过程中的中间产物，以及本机维护文件。Git 会忽略该目录。
