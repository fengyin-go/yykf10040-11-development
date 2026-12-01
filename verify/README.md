# 影像归属交接场景验收

`run_scenario.py` 是任务书操作顺序的可执行验收脚本（仅用 Python 标准库）。

```bash
# 自启隔离后端（独立 sqlite、随机端口），跑完自动关闭：
/workspace/backend/.venv/bin/python /workspace/verify/run_scenario.py

# 或对已在 8000 端口运行、且为干净 I8 基线的服务执行：
SCENARIO_BASE_URL=http://127.0.0.1:8000 \
  /workspace/backend/.venv/bin/python /workspace/verify/run_scenario.py
```

最近一次结果：**65/65 断言通过**，完整输出见 `scenario-report.txt`。

脚本覆盖：P16 登记（A）→ 档案员按补证项移交 A→B（含相同移交重送）→
B 立即补 P18 近景 → 收件台核收封存 P16 → 同一轮待办核对三张照片的上传人/待核状态/
现权限 → A 经现场影像、工序验收、X-Actor 头、规范入口四处提交均被拒且旧登记撤回被拒 →
A 只读回查 → P17 与 I8 旧归档 `DA-I8-R0-01` 核对 → B 经工序验收动作签认 →
P17 原联补传两次幂等 → 经现场影像入口补 P16 原联并跨入口重放 → 归属/凭据不变 →
档案员归档 `DA-I8-R1-01`、按原号只读、归档后写入锁定。

`.runtime/` 是脚本运行期产物（隔离数据库、服务日志），可随时删除。
