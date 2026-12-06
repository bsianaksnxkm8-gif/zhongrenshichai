# 众人拾柴

共享账本：注册登录、勾选分摊、付款码、浏览器自动记录访问 IP。

## Git 推到云端常驻

仓库：https://github.com/bsianaksnxkm8-gif/zhongrenshichai

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/bsianaksnxkm8-gif/zhongrenshichai)

## 重要：数据持久化（否则一重新部署就丢）

Render 免费实例的磁盘会随 **Redeploy 清空**。本项目用 **GitHub 快照**自动备份/恢复：

1. 打开 https://github.com/settings/tokens → **Generate new token (classic)**  
2. 勾选 **`repo`**，生成后复制 Token  
3. Render → 服务 **zhongrenshichai** → **Environment** → Add：
   - `GITHUB_TOKEN` = 你的 Token  
   - `GITHUB_REPO` = `bsianaksnxkm8-gif/zhongrenshichai`  
   - `GITHUB_DATA_BRANCH` = `persist-data`  
4. Save → **Manual Deploy → Deploy latest commit**

之后改账本会自动备份到 `persist-data` 分支的 `runtime/snapshot.zip`；下次启动会自动恢复。

## 本机

`start.bat` / `run-forever.bat`
