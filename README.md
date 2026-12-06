# 众人拾柴

共享账本小站：注册登录、勾选分摊、付款码、浏览器自动记录访问 IP。

## Git 部署到云服务器（推荐）

本仓库可直接挂到 [Render](https://render.com) 等平台，**push 后自动在云端跑**，不依赖你家电脑。

### 一键（Render）

1. 打开：https://dashboard.render.com/select-repo?type=web  
2. 连接 GitHub，选中本仓库 `zhongrenshichai`  
3. 设置：
   - **Runtime**: Python  
   - **Build Command**: `python -c "print(ok)"`  
   - **Start Command**: `python server.py`  
4. Create Web Service → 等部署完成，得到 `https://xxxx.onrender.com`

也可用仓库根目录的 `render.yaml`（Blueprint）导入。

以后改代码：

```bash
git add -A
git commit -m "update"
git push
```

Render 会自动重新部署。

### 说明

- 免费实例会闲置休眠，醒来首开稍慢  
- 免费磁盘可能不持久，重要数据请定期导出 CSV  
- 管理员账号见服务端默认配置（本地开发用）

## 本机开发

```bat
start.bat
```

或常驻本机+隧道：`run-forever.bat`（仅临时外网，不如云部署稳）。
