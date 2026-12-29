# 复核工作台前端

Vue 3 + TypeScript + Vite，零第三方 UI 库，直接消费后端 `/api/v1/reviews*`。

## 开发

```bash
cd frontend
npm install
npm run dev          # http://localhost:5173，自动代理 /api 到 127.0.0.1:8000
```

先在另一终端启动后端：

```bash
.venv\Scripts\python.exe -m inspection_agent.cli serve --port 8000
```

## 构建

```bash
npm run build        # 产物在 dist/
npm run typecheck    # vue-tsc 类型检查
```

## 使用

1. 顶部填入 API Key（默认 `reviewer-local`，需 `reviewer` 及以上角色）。
2. 左侧队列按状态筛选复核任务，点击查看详情。
3. 详情页可「认领」，然后「判定正品 / 判定仿品 / 退回补拍」，**必须填写裁决理由**（写入审计日志）。
4. 「审计日志」按钮需 `admin` 角色 Key（`admin-local`）。

## 环境变量

| 变量 | 说明 | 默认 |
| --- | --- | --- |
| `VITE_API_BASE_URL` | 后端基础地址；留空走 Vite 代理 | 空 |
