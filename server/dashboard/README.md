# DeskMemory 运营后台

在服务的 HTTPS 地址后加 `/admin`。浏览器只加载同源静态文件。不要把后台放到官网静态目录，也不要在浏览器配置 Stripe、Google Cloud 密钥或桌面令牌。

## 验收

1. 核对目标服务的 `RELAY_ADMINS` 只包含获准查看数据的 DeskMemory 账号。留空时无人可以登录。此名单也授予原有管理员权限，调整前先确认名单。建议管理员开启两步验证。
2. 在干净的目标提交上从 server 目录构建。沿用原有服务配置、数据库和密钥。以下命令仅在已经核对过名单的现有服务上使用。先在 Cloud Shell 设置 PROJECT 和 SERVICE。

```bash
gcloud run deploy "${SERVICE:?}" --project "${PROJECT:?}" --region us-west1 \
  --source . --no-traffic --tag admin-check
```

3. 使用输出中的 admin-check 标签网址，确认未登录时无法查看数据。把标签网址赋给 BASE 后运行以下命令，预期依次为 200、401、401。

```bash
for path in admin admin/summary admin/payments; do
  curl -sS -o /dev/null -w '%{http_code}\n' -H 'X-DM-Dashboard: 1' "${BASE:?}/$path"
done
```

4. 管理员自行登录，核对环境、已知账号、近期付款及退出后刷新。标签网址仍可读取目标服务的真实数据。不要向其他人转发密码、验证码或 Cookie。检查完成后另行决定切流或删除临时标签。

## 数据范围

- 登录复用密码、失败次数限制、两步验证和一次性备用码。独立浏览器会话有效期 30 分钟。业务查询只读，登录仍会维护认证记录。
- 每次刷新查询最多 5,000 条账号文档、20,000 条使用记录、5,000 条模型用量。超限时有提示。账号总数排除验证码等系统文档。报告只取最近 200 条的时间、类别、用户标识和评分。
- AI 活跃按 UTC 日去重，含自动请求，不代表成功响应、打开次数或在线人数。动态来自现存字段，旧值可能已覆盖。没有新增客户端埋点。
- 付款页按需读取 Stripe 最近 100 条 charges，仅展示能匹配现有账号的美元记录。受限密钥需有读取权限。筛选合计不等于银行入账或净收入。
