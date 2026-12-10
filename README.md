# 第 6 组 · 基于 AI 智能体的房屋租赁系统

这是「安居租房系统」的软件工程综合实训项目，包含需求定义、需求跟踪、概要设计、数据库设计、六个静态页面原型，以及可运行的 FastAPI 演示版。

## 第一次检查演示

演示版使用 PostgreSQL，支持普通用户找房、发布房源、编辑个人主页、聊天和添加好友。发布者可以确认收到的看房预约、向预约人发送合同，并在对方支付账单后参与双方确认。AI 找房由 DeepSeek 调用房源查询、详情核对等工具，页面可查看调用记录和推荐理由。

### 在 Windows 上启动

1. 安装 Python 3.11 和 PostgreSQL 14，用 pgAdmin 或 `createdb` 创建专用空库 `rent_ai`。
2. 在项目根目录执行以下命令，然后编辑生成的 `.env`，将 `DATABASE_URL` 改为本机数据库连接串。连接串里的密码如含 `@`、`#` 等字符，需要做 URL 编码。

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

3. 初始化数据库并启动应用。首次使用空库时运行 `--create-schema`。如果已经用 pgAdmin 执行过建表脚本，就省略该参数，只初始化演示账号。已有旧版数据库按下方顺序执行迁移。

   ```powershell
   .\.venv\Scripts\python.exe -m app.seed --create-schema
   .\.venv\Scripts\python.exe -m uvicorn app.main:app
   ```

4. 打开 [本机演示站](http://127.0.0.1:8000)，用演示普通用户账号 `13800000000` 和密码 `123456` 登录。接口说明位于 [本机 OpenAPI 文档](http://127.0.0.1:8000/docs)。

`app/seed.py` 初始化演示账号。可在 `.env` 配置固定的随机 `SESSION_SECRET`。

已有旧版数据库请在启动新版应用前运行：

```powershell
.\.venv\Scripts\python.exe -m app.migrate_roles
.\.venv\Scripts\python.exe -m app.migrate_photo_categories
.\.venv\Scripts\python.exe -m app.migrate_catalog_interactions
.\.venv\Scripts\python.exe -m app.migrate_social_and_settlement
.\.venv\Scripts\python.exe -m app.migrate_chat_receipts
.\.venv\Scripts\python.exe -m app.migrate_catalog_contracts
```

迁移会将原租客和房东的账号身份统一为普通用户，沿用原手机号、密码和用户编号。预约、账单与合同仍按记录归属校验。合同中的出租方和承租方由每份合同决定。

### 组员同步代码、文档和数据库

更新当前分支前先保存自己的改动。在项目根目录执行 `git pull --ff-only`，然后运行 `.\.venv\Scripts\python.exe -m pip install -r requirements.txt` 更新依赖。首次拉取时，先按前文创建虚拟环境和 `.env`。代码、Word 文档、数据库表、建表 SQL 和 DM1 会随提交一起拉取。

若要保留自己的数据，按上面的顺序运行迁移。若要完整复现项目负责人电脑上的测试记录，按下面的步骤恢复 [2026-12-10 数据库快照](backups/rent-ai-2026-12-10.zip)。ZIP 内含 PostgreSQL 表结构、演示数据和已上传的房源照片。合同、账单、模拟支付、结算和聊天记录都恢复到快照时点。

1. 准备 PowerShell 7 和正在运行的本机 PostgreSQL 17。用于恢复的 PostgreSQL 账号须有创建数据库的权限。
2. 在 PowerShell 7 中运行下面的命令。按组员电脑上的安装位置修改 `-PgBin`，按需修改 `-Port` 和 `-Username`。脚本会创建新数据库，已有同名数据库时直接退出。

   ```powershell
   .\scripts\Restore-RentalSnapshot.ps1 `
     -Backup ".\backups\rent-ai-2026-12-10.zip" `
     -Database "rent_ai_snapshot_20261210" `
     -PgBin "C:\Program Files\PostgreSQL\17\bin"
   ```

3. 编辑本机 `.env`。将 `DATABASE_URL` 指向新库，用自己的数据库用户名和密码。加上 `HOUSE_PHOTO_DIR`，值填脚本输出的照片目录。需要 AI 找房时填自己的 `DEEPSEEK_API_KEY`。

   ```dotenv
   DATABASE_URL=postgresql+psycopg://postgres:YOUR_DB_PASSWORD@127.0.0.1:5432/rent_ai_snapshot_20261210
   HOUSE_PHOTO_DIR=D:/your-project/_build/snapshot-photos/rent_ai_snapshot_20261210
   ```

4. 启动 `.\.venv\Scripts\python.exe -m uvicorn app.main:app`，打开 [本机演示站](http://127.0.0.1:8000)。用演示账号登录后，到「我的合同」「我的账单」和「我的收款」核对各自有权限的记录。快照已包含表和账号，直接启动即可。

把这项工作交给 Codex 时，可以说「请按 README 的『组员同步代码、文档和数据库』更新当前分支，把仓库里的数据库快照恢复到新数据库，配置 `.env`，启动并核对合同和账单。保留我原来的数据库。」快照恢复后，每台电脑各自写入自己的数据库。需要实时联调时，请让两人访问同一个运行中的网站。

### 房源来源与演示方式

- **杭州公租房**来自杭州市住房保障和房产管理局的公开配租清单，可从房源页打开。申请要求以主管部门公布的资料为准。
- **窝趣官网目录**覆盖广州、北京、上海、深圳、苏州、长沙、昆明、南通和石家庄。公寓起价、房型和展示图片来自采集时的官网页面，当前价格与空房以官网为准。收藏和预约以公寓项目为单位。
- **站内发布**普通用户可提交有权发布的房源，上传照片时可逐张标注客厅、卧室、厨房、卫生间、阳台或其他。房源审核上架后，详情页会显示照片分类。

普通用户可在所有公开详情页收藏和预约，包括公租房档案、外部公寓、本人发布和已租出的房源。记录保存在「我的收藏」「我的预约」。采集房源的预约、合同与收付款在本项目内演示。

采集的外部公寓和公租房统一归入普通用户 `13800000000` 的「我发布的房源」。页面保留来源，并以「站内发布者」展示该账号的姓名。

两个演示普通用户和管理员手机号依次为 `13800000000`、`13800000001`、`13800000002`，演示密码均为 `123456`。配置 `DEEPSEEK_API_KEY` 并重启应用后，可尝试搜索「深圳宝安区 2500 元以内的公寓」。

本机教学房源参考[龙湖冠寓杭州浦沿冠一店](https://iguanyu.com/hz/guanyudetail/87/399)公开的精选温馨单间，使用官网展示的 31 ㎡和租金区间下限作为演示值。楼层、朝向、装修及入住日期为教学参数。站内预约、合同和支付仅写入本机项目。

答辩时可用 `13800000000` 搜索「杭州滨江 2000 元以内、至少 30 平米、带电梯」，展开「查看 Agent 工具调用」。进入教学房源详情可收藏和预约。

- **下架与删除**。在「发布房源 → 我发布的房源」管理本人房源。已上架且无待签或已签合同的房源可下架，已有预约会保留，下架后停止公开展示和接受新预约。未租出且没有预约或合同记录的房源可永久删除，关联照片、收藏和浏览记录一并移除。

### 答辩演示全流程

1. 张建国（`13800000001`）打开王小明（`13800000000`）名下的采集房源。点击发布者姓名查看个人主页，可发消息或申请加好友。双方都可以在「聊天」处理好友申请和查看好友、陌生人消息。
2. 张建国在房源详情预约看房。王小明打开「我的预约 → 收到的预约」，可以查看张建国的主页、联系他并确认预约。
3. 王小明在「我的合同」选择这条已确认且有效的预约，填写租期和条款并发给张建国。房源和承租人由预约决定。采集房源按目录参考月租、押一付一出账。
4. 张建国在「我的合同」获取站内签署码并签署。系统归档合同并自动生成租金和押金账单。站内房源会标记为已租出，采集房源显示已签约状态。
5. 张建国在「我的账单」选中一张账单，以模拟余额或模拟银行卡支付。王小明在「我的收款」确认该账单，随后张建国回到「我的账单」做最终确认。系统生成一条模拟入账记录，账单转为已结算。每张账单独立走这一流程。

### 代码位置

- `app/main.py` 提供页面路由、登录接口、房源接口和 AI 找房入口。
- `app/db.py` 查询 PostgreSQL，`app/seed.py` 初始化演示数据。
- `app/bookings.py` 校验看房时段、执行预约写入，并按数据库约束处理重复预约。
- `app/social.py` 管理用户主页、好友申请、私聊与未读状态。
- `app/listings.py` 处理房源发布、审核、下架、删除、收藏和公告，`app/leases.py` 处理合同和账单。发布者通过 `POST /api/landlord/houses/{id}/unlist` 或 `POST /api/landlord/houses/{id}/delete` 操作，服务端在事务内锁定房源并校验归属和业务记录。
- `app/templates/` 和 `app/static/` 是接通后端的页面，`prototype/` 保留原始界面。

## 项目文档与数据库文件

| 文件 | 用途 |
| --- | --- |
| [第6组-王泳斌-基于AI智能体的房屋租赁系统.docx](第6组-王泳斌-基于AI智能体的房屋租赁系统.docx) | 软件项目需求定义书，说明项目目标、业务流程、功能范围和系统约束。 |
| [第6组_基于AI智能体的房屋租赁系统_需求跟踪矩阵.xlsx](第6组_基于AI智能体的房屋租赁系统_需求跟踪矩阵.xlsx) | 按需求编号记录需求条目及其对应的设计和验证信息。 |
| [第6组_基于AI智能体的房屋租赁系统_概要设计说明书.docx](第6组_基于AI智能体的房屋租赁系统_概要设计说明书.docx) | 说明系统结构、模块职责、业务流程和接口设计。 |
| [第6组_基于AI智能体的房屋租赁系统_数据库表.xls](第6组_基于AI智能体的房屋租赁系统_数据库表.xls) | 数据字典，查阅各表的字段、数据类型、键和业务含义。 |
| [第6组_基于AI智能体的房屋租赁系统_数据库.sql](第6组_基于AI智能体的房屋租赁系统_数据库.sql) | PostgreSQL 14 建表脚本，定义 15 张表、129 个字段及其约束、外键、索引和注释。 |
| [rent_ai.dm1](rent_ai.dm1) | ER/Studio 数据模型，包含 15 个实体。物理模型沿用原文件的 SQL Server 2008 平台来显示兼容类型，PostgreSQL 部分索引记录在模型表备注及建表脚本中。 |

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

1. 先读需求定义书及其运行版验收附录。需求跟踪矩阵和静态原型记录初版设计。
2. 查看概要设计说明书中的运行版模块、接口和数据关系，再启动网站验证操作流程。
3. 用数据字典查字段，用 ER/Studio 查看表关系。如需执行 SQL，请使用空白测试数据库。该脚本会删除并重建同名表。

本地的 `_build/` 保存文档生成、原型截图和数据库建模过程中的中间产物，以及本机维护文件。Git 会忽略该目录。
