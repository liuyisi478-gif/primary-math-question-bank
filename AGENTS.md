# 开发规范

- Python 3.12、SQLite、本地 HTTP + HTML/JavaScript。
- 原始试卷始终只读；数据库与资源默认保存在 data/，禁止提交至 Git。
- 未经明确同意，不上传题目资料、不调用在线或付费 OCR。
- 数据库迁移必须向后兼容，不能丢弃既有题目。
- 标准包使用 standard-package-1.0；题源和题目级卷名、学校名必须一致，旧包继续兼容。
- 保持中文路径支持；错误界面使用中文。
- 修改功能后执行相应测试；修改弹窗需检查实际页面。
- 原始插图不得用生成图替换。AI 答案默认为待审核。
- 上传前检查 git 暂存清单，排除 data、PDF、ZIP、备份、密钥与运行环境。

正式题库主表为 standard_questions；组卷使用 papers / paper_items。Database.initialize() 负责迁移；题目删除为软删除。
