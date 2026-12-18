# StillValid 免费部署指南（GitHub + Render，全程不花钱）

> 目标：把网站上线到 `https://stillvalid.onrender.com` 这样的免费网址。
> 需要两个免费账号：GitHub（你已有 mec8）和 Render（用 GitHub 登录即可，不用绑卡选免费版）。
> 英文按钮名保留原文，照着点就行。

---

## 第 1 步：把代码传到 GitHub

1. 打开 https://github.com/new
2. **Repository name** 填 `stillvalid`，选 **Public**（公开，免费版 GitHub Actions 定时任务需要公开仓库才不限量），点 **Create repository**。
3. 在新仓库页面点 **uploading an existing file**（上传已有文件）链接。
4. 把 `site-health-monitor.zip` 解压，**把解压出来的所有文件和文件夹**拖进上传区（注意：拖里面的内容，不要拖 zip 本身；`.github` 文件夹也要一起传，它负责每天自动检查）。
   - 如果网页拖拽漏掉了 `.github` 文件夹：单独点 **Add file → Create new file**，文件名填 `.github/workflows/daily-check.yml`，把压缩包里同名文件的内容粘贴进去，点 **Commit changes**。
5. 点 **Commit changes** 完成上传。确认仓库里能看到 `app.py`、`render.yaml`、`static` 文件夹。

## 第 2 步：在 Render 部署

1. 打开 https://render.com ，点 **Get Started**，选 **GitHub** 登录并授权。
2. 登录后点右上角 **New +** → **Blueprint**。
3. 找到刚建的 `stillvalid` 仓库，点 **Connect**。
4. Render 会读出 `render.yaml`，显示一个免费 Web 服务 `stillvalid`。它会让你填几个环境变量（Environment Variables），照下表填，填不出的先留空：

   | 变量名 | 填什么 |
   |---|---|
   | `CRON_SECRET` | 自己编一串长随机字符（如 32 位字母数字），记下来，第 3 步要用 |
   | `GUMROAD_PRODUCT_ID` | 先留空（Gumroad 产品建好后再填） |
   | `SMTP_HOST` / `SMTP_USER` / `SMTP_PASS` / `SMTP_FROM` | 先留空（发信服务接好后再填；留空时提醒邮件只写日志、不真发） |

5. 点 **Apply**（或 **Create**），等几分钟，状态变 **Live** 就部署好了。
6. 页面顶部会显示网址，如 `https://stillvalid.onrender.com`，记下来。

> 注意：免费版闲置会休眠，第一次打开要等约 1 分钟唤醒，属正常现象。
> 免费版硬盘是临时的，重启后注册用户数据会丢——验证阶段可以接受，有真实用户前再换免费数据库（Supabase/Neon）。

## 第 3 步：开启每天自动检查（GitHub Actions，免费）

1. 打开你的 GitHub 仓库 → **Settings** → 左侧 **Secrets and variables → Actions**。
2. 点 **New repository secret**，加两个：
   - Name 填 `SITE_URL`，Secret 填第 2 步的网址（如 `https://stillvalid.onrender.com`，末尾不要加 `/`）
   - Name 填 `CRON_SECRET`，Secret 填第 2 步编的那串字符（必须一模一样）
3. 点仓库顶部 **Actions** 标签，如果提示启用，点 **I understand my workflows, enable them**。
4. 左侧点 **Daily expiry check** → **Run workflow** 手动跑一次验证。绿色对勾 = 成功；点进去看日志，应返回 `{"ok": true, "checked": ...}`。
   之后它每天 UTC 08:00（北京时间 16:00）自动跑。

## 第 4 步：部署后验证清单

逐项打勾：

- [ ] 打开网址，首页能显示（第一次慢，等 1 分钟刷新）
- [ ] 在检查框输入 `example.com` 点 **Check SSL**，能出证书到期日和剩余天数
- [ ] 输入你的邮箱 + 一个域名，点监控按钮，提示成功
- [ ] 页脚 **Privacy Policy** / **Terms of Service** 两个链接能打开
- [ ] GitHub Actions 手动跑一次 **Daily expiry check** 是绿的
- [ ] 网址后面加 `/health` 打开，显示 `{"ok": true}`

## 第 5 步：接 Gumroad 收款（有空再做，不挡上线）

1. 注册 https://gumroad.com ，建一个 **Membership** 产品，$9/月，开启 **License keys**（授权码）。
2. 把产品链接替换 `static/index.html` 里的 `https://gumroad.com/l/REPLACE_ME`，重新上传该文件（GitHub 网页点文件 → 铅笔图标编辑 → **Commit changes**，Render 会自动重新部署）。
3. 在 Render 服务页 **Environment** 里把 `GUMROAD_PRODUCT_ID` 填上产品 ID，保存后自动重启。
4. 用另一个邮箱真实买一次（不要用自己的卡买自己的产品，会触发风控），把授权码填进网站激活框，确认能加第 2 个域名。

## 常见问题

- **打开网址一直转圈**：免费版休眠唤醒中，等 1 分钟刷新。
- **Actions 跑失败 401**：两个地方的 `CRON_SECRET` 不一致，重新核对。
- **Actions 跑失败 503**：Render 里没填 `CRON_SECRET`，去 **Environment** 补上。
- **改了代码怎么更新**：在 GitHub 仓库上传/编辑文件并 **Commit changes**，Render 自动重新部署。
- **联系邮箱**：页面里 `support@stillvalid.example` 是占位，换成你真实邮箱（在 `static/index.html`、`static/privacy.html`、`static/terms.html` 三个文件里替换）。
