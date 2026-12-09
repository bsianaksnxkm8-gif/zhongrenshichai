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

## 双重每日备份（防覆盖丢失）

| 层 | 路径 | 说明 |
|----|------|------|
| 实时 | `persist-data` → `runtime/snapshot.zip` | 启动恢复用；会被最新状态覆盖 |
| 云端日备 | `persist-data` → `runtime/daily/YYYY-MM-DD.zip` | **按日留档**，历史日不被冲掉 |
| 本机日备 | `data/backups/YYYY-MM-DD.zip` | 本机副本；默认保留约 60 天 |

服务启动后每小时检查一次；跨日或首次保存会自动写日备。恢复历史：从 `runtime/daily/` 或 `data/backups/` 取对应日期 zip，解出 `bill.db` 覆盖即可。

## 本机

`start.bat` / `run-forever.bat`
