#!/usr/bin/env python3
"""I8 影像归属交接与补证权限办理 —— 端到端验收脚本。

严格按照任务书给定的操作顺序执行：
  1. 从 I8 本轮登记 P16（提交人 A，原件进入现场影像待收）；
  2. 档案员把 P16 所属补证项 BX-I8-01 由 A 移交 B（含相同移交重送）；
  3. B 立即提交同项近景 P18；
  4. 现场影像核收并封存先前登记的 P16 原件；
  5. 打开 I8-R1 同一轮待办，核对 P16/P18（及 P17）的上传人、待核状态、现有补证权限；
  6. A 分别从现场影像、工序验收尝试提交新照片（含 X-Actor 头与旧登记核销动作），均被拒；
  7. A 只读查询自己的原有登记；
  8. 核对 P17 与 I8 旧归档 DA-I8-R0-01（P17 原件已封存、收讫联未同步的基线）；
  9. B 从工序验收提交签认（通用 actions 入口 + 别名重复签认）；
  10. P17 原联补传两次（幂等）；
  11. 经现场影像入口补传 P16 原联并跨入口重放，核对归属/凭据不被改写；
  12. 档案员归档签认，按原归档号读取快照，归档后写操作被锁。

默认自启一个使用独立 sqlite 库的 uvicorn（端口自动选择）；
也可设置 SCENARIO_BASE_URL=http://127.0.0.1:8000 对已运行服务执行（需干净基线）。

仅使用标准库；用后端 .venv 的 python 运行：
  /workspace/backend/.venv/bin/python /workspace/verify/run_scenario.py
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

VERIFY_DIR = Path(__file__).resolve().parent
BACKEND_DIR = VERIFY_DIR.parent / "backend"
RUNTIME_DIR = VERIFY_DIR / ".runtime"
DB_PATH = RUNTIME_DIR / "scenario.sqlite3"
SERVER_LOG = RUNTIME_DIR / "server.log"

CHECKS: list[tuple[str, bool, str]] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond), detail))
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name}" + (f" —— {detail}" if detail and not cond else ""))


class Client:
    def __init__(self, base: str):
        self.base = base.rstrip("/")

    def call(self, method: str, path: str, body: dict | None = None,
             headers: dict | None = None, query: dict | None = None):
        url = self.base + path
        if query:
            url += "?" + urllib.parse.urlencode({k: v for k, v in query.items() if v is not None})
        data = None
        hdrs = {"Content-Type": "application/json"}
        if headers:
            hdrs.update(headers)
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                return exc.code, json.loads(raw)
            except json.JSONDecodeError:
                return exc.code, {"_raw": raw}

    def get(self, path, **kw):
        return self.call("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.call("POST", path, body=body or {}, **kw)


def wait_health(client: Client, timeout: float = 45.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            status, body = client.get("/api/health")
            if status == 200 and body.get("ok"):
                return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


def start_server() -> tuple[subprocess.Popen | None, Client]:
    external = os.environ.get("SCENARIO_BASE_URL")
    if external:
        return None, Client(external)
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        p = Path(str(DB_PATH) + suffix)
        if p.exists():
            p.unlink()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    log_f = open(SERVER_LOG, "w", encoding="utf-8")
    env = dict(os.environ)
    env["WORKBENCH_DB"] = str(DB_PATH)
    env["PYTHONUNBUFFERED"] = "1"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(BACKEND_DIR), env=env, stdout=log_f, stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    client = Client(f"http://127.0.0.1:{port}")
    if not wait_health(client):
        log_f.flush()
        print("!! 后端未就绪，server 日志末尾：")
        print(SERVER_LOG.read_text(encoding="utf-8", errors="replace")[-3000:])
        proc.terminate()
        raise SystemExit(2)
    return proc, client


def find_row(client: Client, module: str, field: str, value: str) -> dict | None:
    status, body = client.get(f"/api/{module}", query={"size": 200})
    if status != 200:
        return None
    return next((r for r in body.get("items", []) if str(r.get(field)) == str(value)), None)


def todo_map(client: Client) -> dict[str, dict]:
    _, todo = client.get("/api/handover/rounds/I8-R1/todo")
    return {p["code"]: p for p in todo.get("photos", [])}, todo


def main() -> int:
    proc, api = start_server()
    try:
        run(api)
    finally:
        if proc is not None:
            import signal
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            except Exception:
                proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()

    failed = [name for name, ok, _ in CHECKS if not ok]
    print("\n" + "=" * 72)
    print(f"验收项 {len(CHECKS) - len(failed)}/{len(CHECKS)} 通过")
    if failed:
        print("失败项：")
        for name, _, detail in CHECKS:
            if not _:
                print(f"  - {name} {detail}")
        print(f"\n服务日志：{SERVER_LOG}")
        return 1
    print("全部场景断言通过：移交按补证项生效、权限同步、旧监理只读、")
    print("核收/收讫联按原提交人入账且幂等、跨入口不改写归属、归档按原号只读。")
    return 0


def run(api: Client) -> None:
    # ---------- S0 基线 ----------
    _, health = api.get("/api/health")
    check("健康检查就绪", health.get("ok") is True, str(health))
    _, board0 = api.get("/api/handover/board", query={"inspection_no": "I8"})
    check("I8 当前轮次为 I8-R1 且进行中",
          board0.get("round", {}).get("code") == "I8-R1"
          and board0["round"].get("status") == "进行中", str(board0.get("round")))
    p17 = next((p for p in board0["todo"]["photos"] if p["code"] == "P17"), None)
    check("基线 P17 已由 A 登记在 BX-I8-02",
          p17 is not None and p17["uploader_actor"] == "A" and p17["item_code"] == "BX-I8-02",
          str(p17))
    rc17 = next((r for r in board0["receipts"] if r["photo_code"] == "P17"), None)
    check("基线 P17 原件已封存但收讫联未入账",
          rc17 is not None and rc17["receipt_status"] == "已核收封存"
          and rc17["slip_status"] == "收讫联未入账"
          and rc17["original_submitter_actor"] == "A", str(rc17))
    _, old_arch = api.get("/api/handover/archives/DA-I8-R0-01")
    check("I8 旧归档 DA-I8-R0-01 可按原归档号读取",
          old_arch.get("archive_no") == "DA-I8-R0-01"
          and {p["code"] for p in old_arch.get("snapshot", {}).get("photos", [])} == {"P09", "P10"},
          str(old_arch)[:200])
    i8_row = find_row(api, "inspection", "登记编号", "I8")
    check("工序验收列表存在 I8 验收单", i8_row is not None and i8_row["id"] > 0, str(i8_row)[:160])

    # ---------- S1 先从 I8 登记 P16（A） ----------
    st, r = api.post("/api/handover/photos", {
        "actor": "A", "inspection_no": "I8", "item_code": "BX-I8-01",
        "code": "P16", "kind": "原件", "shot_date": "2026-12-01",
        "description": "I8 本轮 P16 关键节点拍摄凭记（A 预先登记）",
        "file_ref": "影像库/2026-12/I8/P16.jpg",
    })
    check("S1 A 登记 P16 成功", st == 200 and r.get("ok") is True, f"status={st} body={r}")
    p16 = (r.get("record") or {})
    check("S1 P16 上传人快照为 A、状态待核",
          p16.get("code") == "P16" and p16.get("uploader_actor") == "A"
          and p16.get("check_status") == "待核", str(p16)[:200])
    rc16 = (r.get("data") or {}).get("receipt") or {}
    check("S1 P16 原件进入现场影像待收记录（RC-P16/待核收/归属A）",
          rc16.get("code") == "RC-P16" and rc16.get("receipt_status") == "待核收"
          and rc16.get("original_submitter_actor") == "A"
          and rc16.get("file_registration") == "FILE-P16-20261201", str(rc16)[:200])
    mirror16 = find_row(api, "photo_log", "登记编号", "P16")
    check("S1 P16 镜像到现场影像清单且负责人为监理A",
          mirror16 is not None and mirror16.get("负责人") == "监理A"
          and mirror16.get("补证项编号") == "BX-I8-01", str(mirror16)[:200])

    # ---------- S2 档案员把 P16 所属补证项交给 B ----------
    handover_body = {
        "actor": "档案员", "inspection_no": "I8", "item_code": "BX-I8-01",
        "to_actor": "B", "from_actor": "A",
        "reason": "旧监理 A 不再办理该项本轮补证，档案员开具影像归属移交",
    }
    st, h = api.post("/api/handover/handovers", handover_body)
    check("S2 档案员开具移交记录并生效",
          st == 200 and h.get("ok") is True and h.get("record", {}).get("status") == "已生效"
          and h["record"].get("from_actor") == "A" and h["record"].get("to_actor") == "B",
          f"status={st} body={h}")
    hy_code = h["record"]["code"]
    _, board1 = api.get("/api/handover/board", query={"inspection_no": "I8"})
    item1 = next(i for i in board1["items"] if i["code"] == "BX-I8-01")
    item2 = next(i for i in board1["items"] if i["code"] == "BX-I8-02")
    check("S2 工序验收补证列表：BX-I8-01 当前权限同步为 B（依据移交记录）",
          item1["permission"]["holder_actor"] == "B"
          and hy_code in str(item1["permission"].get("source")), str(item1["permission"]))
    check("S2 P17 所属 BX-I8-02 不跟着换人，权限仍为 A",
          item2["permission"]["holder_actor"] == "A"
          and item2["permission"]["status"] == "有效", str(item2["permission"]))
    # 相同移交重送
    st, hdup = api.post("/api/handover/handovers", dict(handover_body))
    check("S2 相同移交重送幂等：回原记录、不新增权限",
          hdup.get("ok") is True and hdup.get("duplicated") is True
          and hdup.get("record", {}).get("code") == hy_code, str(hdup)[:240])
    _, hlist = api.get("/api/handover/handovers", query={"inspection_no": "I8"})
    check("S2 I8 移交记录只有一份", hlist.get("total") == 1 and len(hlist.get("items", [])) == 1,
          str(hlist)[:200])
    _, todo1 = api.get("/api/handover/rounds/I8-R1/todo")
    active_item1 = [g for g in todo1["grants"] if g["item_code"] == "BX-I8-01" and g["status"] == "有效"]
    active_item2 = [g for g in todo1["grants"] if g["item_code"] == "BX-I8-02" and g["status"] == "有效"]
    check("S2 每项恰有一条有效本轮权限（项1=B，项2=A）",
          len(active_item1) == 1 and active_item1[0]["actor"] == "B"
          and len(active_item2) == 1 and active_item2[0]["actor"] == "A",
          f"item1={active_item1} item2={active_item2}")

    # ---------- S3 交接后 B 马上补同项近景 ----------
    st, bshot = api.post("/api/handover/photos", {
        "actor": "B", "inspection_no": "I8", "item_code": "BX-I8-01",
        "code": "P18", "kind": "近景", "shot_date": "2026-12-01",
        "description": "B 接手当天补的 P16 同项近景，不等 A 原件齐套",
        "file_ref": "影像库/2026-12/I8/P18-closeup.jpg",
    })
    p18 = bshot.get("record") or {}
    check("S3 B 移交后立即提交 P18 近景成功，上传人 B、待核",
          st == 200 and bshot.get("ok") is True and p18.get("code") == "P18"
          and p18.get("uploader_actor") == "B" and p18.get("check_status") == "待核",
          f"status={st} body={bshot}")
    mirror18 = find_row(api, "photo_log", "登记编号", "P18")
    check("S3 P18 镜像现场影像且负责人为监理B",
          mirror18 is not None and mirror18.get("负责人") == "监理B", str(mirror18)[:160])

    # ---------- S4 现场影像核收先前登记的 P16 ----------
    st, rc = api.post("/api/handover/receipts/receive",
                      {"actor": "影像收件台", "photo_code": "P16"})
    rec = rc.get("record") or {}
    check("S4 影像收件台核收并封存 P16",
          rc.get("ok") is True and rec.get("receipt_status") == "已核收封存"
          and rec.get("seal_no") == "SEAL-P16" and rec.get("intake_actor_name") == "影像收件台",
          f"status={st} body={rc}")
    check("S4 核收归属按原提交人 A + 文件登记，不算 B 提交",
          rec.get("original_submitter_actor") == "A"
          and rec.get("file_registration") == "FILE-P16-20261201", str(rec)[:220])
    st, rcdup = api.post("/api/handover/receipts/receive",
                         {"actor": "intake", "photo_code": "P16"})
    check("S4 重复核收幂等", rcdup.get("ok") is True and rcdup.get("duplicated") is True,
          str(rcdup)[:200])
    _, pending = api.get("/api/handover/receipts", query={"round_code": "I8-R1", "status": "待核收"})
    check("S4 同一轮待收记录已清空（P16/P17 均已封存）",
          pending.get("total") == 0, str(pending.get("items"))[:200])

    # ---------- S5 打开同一轮待办核对两张照片 ----------
    photos, todo = todo_map(api)
    print("\n---- I8-R1 同一轮待办核对表 ----")
    print(f"{'照片':<5}{'补证项':<11}{'种类':<6}{'上传人':<8}{'待核状态':<6}{'原件核收':<10}{'收讫联':<12}{'现权限人'}")
    for code in ("P16", "P17", "P18"):
        p = photos.get(code)
        if not p:
            print(f"{code:<5} 缺失")
            continue
        r = p.get("receipt")
        print(f"{code:<5}{p.get('item_code',''):<11}{str(p.get('kind')):<6}"
              f"{p.get('uploader_name'):<8}{p.get('check_status'):<6}"
              f"{(r or {}).get('receipt_status','近景直传'):<10}"
              f"{(r or {}).get('slip_status','无需'):<12}"
              f"{(p.get('current_permission') or {}).get('holder_name','')}")
    print("--------------------------------\n")
    p16v, p18v, p17v = photos.get("P16"), photos.get("P18"), photos.get("P17")
    check("S5 P16 上传人=A、待核；原件已封存；收讫联此时未入账；现权限=B",
          p16v is not None and p16v["uploader_actor"] == "A"
          and p16v["check_status"] == "待核"
          and p16v["receipt"]["receipt_status"] == "已核收封存"
          and p16v["receipt"]["slip_status"] == "收讫联未入账"
          and p16v["current_permission"]["holder_actor"] == "B",
          str(p16v)[:300])
    check("S5 P18 近景上传人=B、待核、无原件收讫环节、现权限=B",
          p18v is not None and p18v["uploader_actor"] == "B"
          and p18v["check_status"] == "待核" and p18v.get("receipt") is None
          and p18v["current_permission"]["holder_actor"] == "B", str(p18v)[:300])
    check("S5 P17 上传人=A、原件封存/收讫联未入账、权限仍=A（不随交接换人）",
          p17v is not None and p17v["uploader_actor"] == "A"
          and p17v["receipt"]["slip_status"] == "收讫联未入账"
          and p17v["current_permission"]["holder_actor"] == "A", str(p17v)[:300])
    check("S5 同一轮待办共 3 张凭据且编号唯一",
          len(photos) == 3 and set(photos) == {"P16", "P17", "P18"}, str(sorted(photos)))

    # ---------- S6 A 从两个入口尝试新照片，均被拒 ----------
    a_photo_log_body = {"actor": "A", "values": {
        "拍摄日期": "2026-12-01", "拍摄部位": "I8 / BX-I8-01",
        "影像描述": "A 移交后从现场影像入口抢提的新照片 P19",
        "存储位置": "影像库/2026-12/I8/P19.jpg", "登记编号": "P19",
        "工序编号": "I8", "补证轮次": "I8-R1", "补证项编号": "BX-I8-01", "影像编号": "P19",
    }}
    st, rej1 = api.post("/api/photo_log", a_photo_log_body)
    check("S6 A 从现场影像提交新照片被拒（越权）",
          st == 200 and rej1.get("ok") is False and "越权" in rej1.get("message", ""),
          f"status={st} body={rej1}")
    st, rej2 = api.post("/api/inspection", {"actor": "A", "values": {
        "工序名称": "I8 主体结构钢筋工序", "验收日期": "2026-12-01", "验收结果": "补证",
        "影像描述": "A 从工序验收直接提交的新照片 P20",
        "工序编号": "I8", "补证轮次": "I8-R1", "补证项编号": "BX-I8-01", "影像编号": "P20",
    }})
    check("S6 A 从工序验收直接提交新照片被拒（越权）",
          st == 200 and rej2.get("ok") is False and "越权" in rej2.get("message", ""),
          f"status={st} body={rej2}")
    # X-Actor 头兜底
    st, rej3 = api.post("/api/photo_log", {"values": {
        "拍摄日期": "2026-12-01", "拍摄部位": "I8/BX-I8-01",
        "影像描述": "A 用 X-Actor 头提交 P21", "登记编号": "P21",
        "补证轮次": "I8-R1", "补证项编号": "BX-I8-01", "影像编号": "P21",
    }}, headers={"X-Actor": "A"})
    check("S6 不带 body actor、仅 X-Actor:A 的现场影像提交同样被拒",
          rej3.get("ok") is False and "越权" in rej3.get("message", ""), str(rej3))
    # 规范入口同样拒绝
    st, rej4 = api.post("/api/handover/photos", {
        "actor": "A", "item_code": "BX-I8-01", "code": "P22", "kind": "近景",
        "description": "A 走规范补证入口再试",
    })
    check("S6 A 走交接规范入口为已移交项新增也被拒",
          rej4.get("ok") is False and "越权" in rej4.get("message", ""), str(rej4))
    # 防落库
    _, ap = api.get("/api/handover/photos", query={"uploader": "A"})
    a_codes = {p["code"] for p in ap.get("items", [])}
    check("S6 被拒照片 P19/P20/P21/P22 均未落库",
          not ({ "P19", "P20", "P21", "P22"} & a_codes) and not any(
              find_row(api, m, "登记编号", c) for m in ("photo_log",) for c in ("P19", "P20", "P21", "P22")),
          f"A 名下照片={sorted(a_codes)}")
    # A 对 P16 旧镜像执行核销/撤回动作 → 只读拒绝，状态不变
    p16_id = mirror16["id"]
    st, act = api.post(f"/api/photo_log/{p16_id}/actions",
                       {"action": "撤回记录", "actor": "A"})
    check("S6 A 对自己的 P16 旧登记执行撤回/核销被拒（只读）",
          act.get("ok") is False and ("只读" in act.get("message", "") or "越权" in act.get("message", "")),
          str(act))
    mirror16_after = find_row(api, "photo_log", "登记编号", "P16")
    check("S6 P16 镜像状态未被 A 的动作改写（仍为 待确认）",
          mirror16_after is not None and mirror16_after.get("status") == "待确认",
          str(mirror16_after.get("status") if mirror16_after else None))

    # ---------- S7 A 查原有登记（只读） ----------
    check("S7 A 可回查自己已提交的 P16、P17（不含 B 的 P18）",
          {"P16", "P17"} <= a_codes and "P18" not in a_codes, str(sorted(a_codes)))
    st, detail16 = api.get(f"/api/photo_log/{p16_id}")
    check("S7 A 读取 P16 现场影像登记详情成功（只读访问开放）",
          st == 200 and detail16.get("登记编号") == "P16", f"status={st}")
    _, my_handovers = api.get("/api/handover/handovers", query={"item_code": "BX-I8-01"})
    check("S7 移交记录对 A 可见且载明交出人 A / 接收人 B",
          my_handovers.get("total") == 1
          and my_handovers["items"][0]["from_actor"] == "A"
          and my_handovers["items"][0]["to_actor"] == "B", str(my_handovers)[:200])

    # ---------- S8 另查 P17 与 I8 旧归档（封存未同步状态） ----------
    _, p17list = api.get("/api/handover/photos", query={"item_code": "BX-I8-02"})
    p17row = p17list["items"][0]
    check("S8 P17 实际归属始终是 A（另一补证项）",
          p17row["code"] == "P17" and p17row["uploader_actor"] == "A", str(p17row)[:160])
    st, old_arch2 = api.get("/api/handover/archives/DA-I8-R0-01")
    check("S8 I8 旧归档快照含当时文件 P09/P10 且提交人 A",
          st == 200
          and [(p["code"], p["uploader_actor"]) for p in old_arch2["snapshot"]["photos"]]
          == [("P09", "A"), ("P10", "A")], str(old_arch2)[:240])
    _, arch_list = api.get("/api/handover/archives", query={"inspection_no": "I8"})
    arch_nos = {a["archive_no"] for a in arch_list.get("items", [])}
    check("S8 归档列表目前只有旧归档 DA-I8-R0-01（本轮尚未归档）",
          arch_nos == {"DA-I8-R0-01"}, str(arch_nos))

    # ---------- S9 封存未同步时 B 从工序验收提交签认 ----------
    i8_id = i8_row["id"]
    st, sign = api.post(f"/api/inspection/{i8_id}/actions",
                        {"action": "补证签认", "actor": "B",
                         "values": {"note": "P17 收讫联迟到，先签认本轮"}})
    sign_entry = sign.get("entry") or {}
    recon = sign_entry.get("reconciliation") or {}
    check("S9 B 经工序验收通用动作入口提交本轮签认成功",
          sign.get("ok") is True and str(sign_entry.get("code", "")).startswith("SIGN-")
          and "B" in sign.get("message", ""), f"status={st} body={sign}")
    check("S9 签认核对本轮实际影像 3 张、提交人 A=2(P16/P17) B=1(P18)",
          recon.get("photo_count") == 3 and recon.get("by_submitter") == {"监理A": 2, "监理B": 1},
          str(recon.get("by_submitter")))
    unposted = {x["photo_code"] for x in recon.get("unposted_slips", [])}
    check("S9 签认时 P16、P17 收讫联均未同步（允许迟到后补传继续本轮）",
          {"P16", "P17"} <= unposted, str(unposted))
    st, sign_dup = api.post(f"/api/inspection/{i8_id}/actions",
                            {"action": "提交签认", "actor": "B"})
    check("S9 重复签认（别名动作）幂等，不产生第二份签认",
          sign_dup.get("ok") is True and "不重复" in sign_dup.get("message", "")
          and (sign_dup.get("entry") or {}).get("code") == sign_entry.get("code"),
          str(sign_dup)[:220])
    _, signoff_todo = api.get("/api/handover/rounds/I8-R1/todo")
    check("S9 本轮签认记录恰有一条", len(signoff_todo.get("signoffs", [])) == 1,
          str(len(signoff_todo.get("signoffs", []))))

    # ---------- S10 P17 原联补传两次 ----------
    slip_body = {"actor": "影像收件台", "photo_code": "P17", "slip_no": "SLIP-P17-001"}
    st, slip1 = api.post("/api/handover/receipts/slip", slip_body)
    post1 = slip1.get("record") or {}
    check("S10 第一次补传 P17 原联：入账 POST-RC-P17，归属 A",
          slip1.get("ok") is True and slip1.get("duplicated") is False
          and post1.get("code") == "POST-RC-P17"
          and post1.get("original_submitter_actor") == "A"
          and post1.get("slip_no") == "SLIP-P17-001", str(slip1)[:240])
    st, slip2 = api.post("/api/handover/receipts/slip", dict(slip_body))
    check("S10 第二次补传同一原联：幂等回原台账，不重复记账",
          slip2.get("ok") is True and slip2.get("duplicated") is True
          and (slip2.get("record") or {}).get("code") == "POST-RC-P17", str(slip2)[:240])
    _, postings = api.get("/api/handover/postings", query={"round_code": "I8-R1"})
    p17_posts = [p for p in postings.get("items", []) if p["photo_code"] == "P17"]
    check("S10 P17 在台账中只算一次", len(p17_posts) == 1, str(postings.get("items"))[:240])

    # ---------- S11 切换入口补 P16 原联 + 跨入口重放 + 归属核对 ----------
    st, p16_slip_act = api.post(f"/api/photo_log/{p16_id}/actions",
                                {"action": "补传收讫联", "actor": "intake",
                                 "values": {"slip_no": "SLIP-P16-001"}})
    check("S11 经现场影像入口补传 P16 原联成功，台账归属原提交人 A",
          p16_slip_act.get("ok") is True
          and (p16_slip_act.get("entry") or {}).get("code") == "POST-RC-P16"
          and "监理A" in p16_slip_act.get("message", ""), str(p16_slip_act)[:260])
    st, p16_slip_act2 = api.post(f"/api/photo_log/{p16_id}/actions",
                                 {"action": "补传原联", "actor": "B",
                                  "values": {"slip_no": "SLIP-P16-001"}})
    check("S11 经工序/影像另一入口重放同一原联仍幂等",
          p16_slip_act2.get("ok") is True and "重复" in p16_slip_act2.get("message", "")
          and (p16_slip_act2.get("entry") or {}).get("code") == "POST-RC-P16",
          str(p16_slip_act2)[:240])
    st, p16_slip_canon = api.post("/api/handover/receipts/slip",
                                  {"actor": "B", "photo_code": "P16", "slip_no": "SLIP-P16-001"})
    check("S11 规范接口再次重放 P16 原联同样不重复",
          p16_slip_canon.get("duplicated") is True, str(p16_slip_canon)[:200])
    _, postings2 = api.get("/api/handover/postings", query={"round_code": "I8-R1"})
    posts = postings2.get("items", [])
    check("S11 全轮台账恰两条收讫联入账（P16、P17 各一），照片不被算两次",
          len(posts) == 2 and {p["photo_code"] for p in posts} == {"P16", "P17"},
          str([(p["code"], p["photo_code"]) for p in posts]))
    check("S11 两条入账的实际归属都是原提交人 A（不因入口/操作人 B 改写）",
          all(p["original_submitter_actor"] == "A" for p in posts), str(posts)[:260])
    photos2, todo2 = todo_map(api)
    check("S11 切换入口后照片上传人不变：P16=A、P17=A、P18=B",
          photos2["P16"]["uploader_actor"] == "A"
          and photos2["P17"]["uploader_actor"] == "A"
          and photos2["P18"]["uploader_actor"] == "B",
          str({c: p["uploader_actor"] for c, p in photos2.items()}))
    check("S11 收讫联状态同步：P16/P17 已入账，P18 近景无需收讫联",
          photos2["P16"]["receipt"]["slip_status"] == "收讫联已入账"
          and photos2["P17"]["receipt"]["slip_status"] == "收讫联已入账"
          and photos2["P18"]["receipt"] is None,
          str({c: (p.get("receipt") or {}).get("slip_status") for c, p in photos2.items()}))
    perm_after = {p["item_code"]: p["holder_actor"] for p in todo2["permissions"]}
    check("S11 补证权限不因核收/入账/切换入口改变：项1=B、项2=A",
          perm_after == {"BX-I8-01": "B", "BX-I8-02": "A"}, str(perm_after))
    hy_after = api.get("/api/handover/handovers", query={"inspection_no": "I8"})[1]
    check("S11 移交记录仍只有一份有效本轮权限来源", hy_after.get("total") == 1, str(hy_after)[:160])

    # ---------- S12 归档签认 + 原归档号只读 ----------
    st, ar = api.post("/api/handover/archive", {"actor": "档案员", "inspection_no": "I8"})
    arch = ar.get("record") or {}
    check("S12 档案员归档签认成功，原归档号 DA-I8-R1-01",
          ar.get("ok") is True and arch.get("archive_no") == "DA-I8-R1-01", f"status={st} body={ar}")
    check("S12 归档核对本轮实际影像 3 张及提交人 A:2/B:1",
          arch.get("photo_count") == 3 and arch.get("submitters") == {"监理A": 2, "监理B": 1}
          and {p["code"] for p in arch.get("snapshot", {}).get("photos", [])} == {"P16", "P17", "P18"},
          str(arch.get("submitters")))
    st, ardup = api.post("/api/handover/archive", {"actor": "档案员", "inspection_no": "I8"})
    check("S12 重复归档幂等，沿用同一归档号",
          ardup.get("duplicated") is True
          and (ardup.get("record") or {}).get("archive_no") == "DA-I8-R1-01", str(ardup)[:200])
    st, snap = api.get("/api/handover/archives/DA-I8-R1-01")
    snap_uploaders = {p["code"]: p["uploader_actor"] for p in snap.get("snapshot", {}).get("photos", [])}
    check("S12 按原归档号读取当时快照，上传人冻结为 P16=A/P17=A/P18=B",
          st == 200 and snap_uploaders == {"P17": "A", "P16": "A", "P18": "B"}
          and snap["snapshot"]["round"]["status"] == "已归档", str(snap_uploaders))
    st, locked = api.post("/api/handover/photos", {
        "actor": "B", "item_code": "BX-I8-01", "code": "P23", "kind": "近景", "description": "归档后试图新增"})
    check("S12 归档后本轮登记被锁", locked.get("ok") is False and "已归档" in locked.get("message", ""),
          str(locked)[:200])
    st, locked2 = api.post("/api/inspection", {"actor": "A", "values": {
        "工序名称": "I8", "验收日期": "2026-12-01", "验收结果": "x",
        "补证轮次": "I8-R1", "补证项编号": "BX-I8-01", "影像编号": "P24"}})
    check("S12 归档后经工序验收入口提交同样被锁/拒",
          locked2.get("ok") is False, str(locked2)[:200])
    st, old_after = api.get("/api/handover/archives/DA-I8-R0-01")
    check("S12 I8 旧归档 DA-I8-R0-01 内容不受本轮归档影响",
          st == 200 and [p["code"] for p in old_after["snapshot"]["photos"]] == ["P09", "P10"],
          str(old_after)[:160])
    _, arch_list2 = api.get("/api/handover/archives", query={"inspection_no": "I8"})
    check("S12 I8 现有两个归档号（旧 R0 + 本轮 R1），均可按号读取",
          {a["archive_no"] for a in arch_list2.get("items", [])} == {"DA-I8-R0-01", "DA-I8-R1-01"},
          str([a["archive_no"] for a in arch_list2.get("items", [])]))
    _, actors = api.get("/api/handover/actors")
    check("附加 操作人目录含四类身份", {a["id"] for a in actors.get("items", [])} ==
          {"archivist", "A", "B", "intake"}, str(actors)[:200])


if __name__ == "__main__":
    sys.exit(main())
