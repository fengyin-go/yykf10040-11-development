"""影像归属交接与补证权限领域服务。

业务主线（I8 本轮补证）：

1. 监理在工序验收的补证轮次里登记拍摄凭记（P16/P17…），登记即锁定“当时提交人”；
   原件另由现场影像收件台从待收记录核收、封存，核收记录只认原提交人。
2. 档案员按“补证项”开影像归属移交记录，把该项本轮补证权限从旧监理交给新监理；
   移交只作用于记录上点名的补证项，同一工序的其他补证项不跟着换人。
3. 移交生效后新监理可立即在原轮次补近景，不必等旧提交人的原件齐套；
   旧监理对自己的旧登记只剩只读权限，再提交/替换/核销一律按越权拒绝。
4. 晚到的原件核收、收讫联入账始终按原提交人与文件登记接入，不改写上传人，
   不恢复旧权限；收讫联重复补传、相同移交重复重送都幂等，不产生两份有效权限、
   不把一张照片算两次。
5. 归档签认前核对本轮实际用到的影像与提交人；归档后只按原归档号读取当时快照。

“实际封存原件”（hd_receipt）与“当前补证权限”（hd_grant / hd_item.holder）
是两套独立记录；收讫联（hd_posting）只能证明原提交人的那一张照片。
"""
from __future__ import annotations

import copy
from datetime import datetime
from typing import Any

from app.store import store

# ---- 集合键：与通用 18 模块一样存放在 sqlite 的 modules 表中 ----
K_ROUND = "hd_round"          # 补证轮次（挂在工序验收单，如 I8 的本轮）
K_ITEM = "hd_item"            # 补证项（权限移交的最小单位）
K_GRANT = "hd_grant"          # 补证权限授予记录（每项同一时刻只有一条有效）
K_PHOTO = "hd_photo"          # 补证影像/拍摄凭记（P16、P17、P18…）
K_HANDOVER = "hd_handover"    # 影像归属移交记录（档案员开具）
K_RECEIPT = "hd_receipt"      # 原件核收/封存记录 + 收讫联状态
K_POSTING = "hd_posting"      # 收讫联向工序验收入账的台账记录
K_SIGNOFF = "hd_signoff"      # 工序验收本轮签认
K_ARCHIVE = "hd_archive"      # 归档记录（含不可变快照与原归档号）


class DomainError(Exception):
    """业务规则拒绝：路由层统一转成 {ok: false, message}。"""


# ---- 操作人目录：当前系统没有登录态，用显式 actor 表达身份与角色 ----
ACTOR_DIRECTORY: list[dict[str, str]] = [
    {"id": "archivist", "name": "档案员", "role": "档案员",
     "aliases": "档案员|档案管理员|档案员（周）|archivist|archive|danganyuan"},
    {"id": "A", "name": "监理A", "role": "监理",
     "aliases": "A|a|监理A|旧监理A|老监理A|旧监理"},
    {"id": "B", "name": "监理B", "role": "监理",
     "aliases": "B|b|监理B|新监理B|新监理"},
    {"id": "intake", "name": "影像收件台", "role": "影像收件台",
     "aliases": "影像收件台|收件台|影像收件|现场影像收件台|现场影像|intake|photo_desk|photo"},
]

_ACTOR_BY_KEY: dict[str, dict[str, str]] = {}
for _actor in ACTOR_DIRECTORY:
    _ACTOR_BY_KEY[_actor["id"].lower()] = _actor
    _ACTOR_BY_KEY[_actor["name"]] = _actor
    for _alias in _actor["aliases"].split("|"):
        _ACTOR_BY_KEY[_alias.strip().lower()] = _actor


def resolve_actor(actor: str | None) -> dict[str, str] | None:
    """把 actor 标识（id / 姓名 / 别名）解析成目录里的操作人；空值返回 None。"""
    if actor is None:
        return None
    key = str(actor).strip()
    if not key:
        return None
    found = _ACTOR_BY_KEY.get(key.lower()) or _ACTOR_BY_KEY.get(key)
    if found is None:
        raise DomainError(f"未知操作人「{key}」，请使用：档案员 / 监理A / 监理B / 影像收件台")
    return dict(found)


def require_actor(actor: str | None) -> dict[str, str]:
    resolved = resolve_actor(actor)
    if resolved is None:
        raise DomainError("缺少操作人身份（actor）：请先选择当前办理人")
    return resolved


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def compact_today() -> str:
    return datetime.now().strftime("%Y%m%d")


# 通用模块提交里识别“补证上下文”的字段别名
CONTEXT_ALIASES = {
    "inspection_no": ["工序编号", "工序号", "工序验收编号", "inspection_no", "inspection", "order_no"],
    "round_code": ["补证轮次", "轮次编号", "本轮编号", "round_code", "round", "round_no"],
    "item_code": ["补证项编号", "补证项", "补证项号", "item_code", "item", "supplement_item"],
}


def supplement_context(values: dict[str, Any]) -> dict[str, str] | None:
    """从通用登记 payload 中提取 I8/轮次/补证项上下文；没有补证链接则返回 None。"""
    ctx: dict[str, str] = {}
    for target, aliases in CONTEXT_ALIASES.items():
        for alias in aliases:
            raw = values.get(alias)
            if raw is not None and str(raw).strip():
                ctx[target] = str(raw).strip()
                break
    marker = str(values.get("业务类型") or values.get("类型") or "").strip()
    linked = bool(ctx.get("item_code") or ctx.get("round_code") or marker in ("补证影像", "补证提交", "补证"))
    return ctx if linked else None


class HandoverDomain:
    """无状态外观 + 对 store 中 hd_* 集合的事务化读写。"""

    # ---------- 基础读写 ----------
    def _rows(self, key: str) -> list[dict[str, Any]]:
        return store.rows(key)

    def _insert(self, key: str, data: dict[str, Any]) -> dict[str, Any]:
        with store.edit(key):
            rows = store.rows(key)
            new_id = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            row = {"id": new_id, **data}
            rows.append(row)
            return copy.deepcopy(row)

    def _update(self, key: str, row_id: int, **changes: Any) -> dict[str, Any]:
        with store.edit(key):
            row = store.find(key, int(row_id))
            if row is None:
                raise DomainError(f"记录 {key}#{row_id} 不存在")
            row.update(changes)
            return copy.deepcopy(row)

    def _find(self, key: str, **criteria: Any) -> dict[str, Any] | None:
        for row in self._rows(key):
            if all(str(row.get(k)) == str(v) for k, v in criteria.items() if v is not None):
                return copy.deepcopy(row)
        return None

    def _find_all(self, key: str, **criteria: Any) -> list[dict[str, Any]]:
        out = []
        for row in self._rows(key):
            if all(str(row.get(k)) == str(v) for k, v in criteria.items() if v is not None):
                out.append(copy.deepcopy(row))
        return out

    def _next_code(self, key: str, prefix: str, field: str = "code") -> str:
        seq = 0
        for row in self._rows(key):
            code = str(row.get(field, ""))
            tail = code[len(prefix):] if code.startswith(prefix) else code
            try:
                seq = max(seq, int("".join(ch for ch in tail if ch.isdigit()) or 0))
            except ValueError:
                continue
        return f"{prefix}{seq + 1:03d}"

    # ---------- 轮次 / 补证项 / 权限 ----------
    def get_round(self, inspection_no: str | None = None, round_code: str | None = None) -> dict[str, Any]:
        if round_code:
            round_row = self._find(K_ROUND, code=round_code)
            if round_row is None:
                raise DomainError(f"补证轮次 {round_code} 不存在")
            return round_row
        if inspection_no:
            rounds = [r for r in self._rows(K_ROUND) if r.get("inspection_no") == inspection_no]
            if not rounds:
                raise DomainError(f"工序验收单 {inspection_no} 没有补证轮次")
            current = [r for r in rounds if r.get("current") and r.get("status") != "已归档"]
            return copy.deepcopy((current or rounds)[-1])
        raise DomainError("需要指定工序编号或补证轮次")

    def get_item(self, item_code: str) -> dict[str, Any]:
        item = self._find(K_ITEM, code=item_code)
        if item is None:
            raise DomainError(f"补证项 {item_code} 不存在（请先在工序验收补证列表中核对编号）")
        return item

    def active_grant(self, item_code: str) -> dict[str, Any] | None:
        grants = [
            g for g in self._rows(K_GRANT)
            if g.get("item_code") == item_code and g.get("status") == "有效"
        ]
        if len(grants) > 1:
            # 不变量兜底：同一补证项同一时刻只能有一条有效本轮权限。
            raise DomainError(f"补证项 {item_code} 存在 {len(grants)} 条有效补证权限，数据异常")
        return copy.deepcopy(grants[0]) if grants else None

    def _assert_round_open(self, round_row: dict[str, Any], action: str) -> None:
        if round_row.get("status") == "已归档":
            raise DomainError(
                f"轮次 {round_row['code']} 已归档（归档号 {round_row.get('archive_no')}），"
                f"不能再{action}；归档后只能按原归档号读取当时的文件"
            )

    def permission_view(self, item: dict[str, Any]) -> dict[str, Any]:
        grant = self.active_grant(item["code"])
        if grant:
            holder = resolve_actor(grant.get("actor")) or {"id": grant.get("actor"), "name": grant.get("actor_name", grant.get("actor"))}
            return {
                "item_code": item["code"],
                "holder_actor": grant["actor"],
                "holder_name": grant.get("actor_name") or holder.get("name"),
                "status": "有效",
                "source": grant.get("source", "初始登记"),
                "grant_code": grant.get("code"),
                "granted_at": grant.get("granted_at"),
            }
        return {
            "item_code": item["code"],
            "holder_actor": item.get("holder_actor"),
            "holder_name": item.get("holder_name"),
            "status": "无有效权限",
            "source": item.get("holder_source", ""),
            "grant_code": None,
            "granted_at": None,
        }

    # ---------- 1) 补证影像登记（P16 由 A 在 I8 本轮登记） ----------
    def register_photo(
        self,
        *,
        actor: str | None,
        item_code: str,
        inspection_no: str | None = None,
        round_code: str | None = None,
        code: str | None = None,
        kind: str = "原件",
        description: str = "",
        file_ref: str = "",
        file_registration: str | None = None,
        shot_date: str | None = None,
        source_entry: str = "handover",
    ) -> dict[str, Any]:
        operator = require_actor(actor)
        item = self.get_item(item_code)
        round_row = self.get_round(
            inspection_no=inspection_no or item.get("inspection_no"),
            round_code=round_code or item.get("round_code"),
        )
        self._assert_round_open(round_row, "登记补证影像")
        if item.get("round_code") != round_row["code"]:
            raise DomainError(
                f"补证项 {item_code} 属于轮次 {item.get('round_code')}，"
                f"与当前轮次 {round_row['code']} 不一致"
            )

        grant = self.active_grant(item_code)
        if grant is None:
            raise DomainError(f"补证项 {item_code} 尚无有效补证权限，不能登记影像")
        if grant["actor"] != operator["id"]:
            raise DomainError(
                f"越权：补证项 {item_code} 的本轮补证权限当前属于 "
                f"{grant.get('actor_name')}（{grant.get('source')}）；"
                f"{operator['name']} 不能在该补证项新增影像。"
                f"移交生效后，原监理对自己已提交的登记只有只读权限"
            )

        # 编号与幂等：同一影像编号 + 同一提交人重送，沿用原登记，不重复建单。
        if code:
            existing = self._find(K_PHOTO, code=code)
            if existing is not None:
                if existing.get("uploader_actor") == operator["id"] and existing.get("item_code") == item_code:
                    return {
                        "ok": True,
                        "duplicated": True,
                        "message": f"影像 {code} 已由 {operator['name']} 登记，重送沿用原登记，不重复计数",
                        "photo": existing,
                        "receipt": self._find(K_RECEIPT, photo_code=code),
                    }
                raise DomainError(
                    f"影像编号 {code} 已由 {existing.get('uploader_name')} 在补证项 "
                    f"{existing.get('item_code')} 登记，不能改写或重复登记"
                )
        else:
            nums = []
            for row in self._rows(K_PHOTO):
                digits = "".join(ch for ch in str(row.get("code", "")) if ch.isdigit())
                if digits:
                    nums.append(int(digits))
            code = f"P{max(nums, default=0) + 1}"

        today = today_text()
        file_ref = file_ref or f"影像库/{round_row['inspection_no']}/{code}.jpg"
        file_registration = file_registration or f"FILE-{code}-{compact_today()}"
        stamp = now_text()
        photo = self._insert(K_PHOTO, {
            "code": code,
            "round_code": round_row["code"],
            "inspection_no": round_row["inspection_no"],
            "item_code": item["code"],
            "item_title": item.get("title", ""),
            "kind": kind or "原件",
            "description": description or f"{code} 补证影像",
            "shot_date": shot_date or today,
            "file_ref": file_ref,
            "file_registration": file_registration,
            "uploader_actor": operator["id"],      # 提交人快照：此后任何入口都不改写
            "uploader_name": operator["name"],
            "registered_at": stamp,
            "reg_status": "已登记",
            "check_status": "待核",                 # 待核状态
            "adopted": True,                        # 本轮实际采用凭据
            "source_entry": source_entry,
            "receipt_code": None,
            "posting_code": None,
        })

        receipt = None
        if (kind or "原件") == "原件":
            # 原件待收记录：按“当时提交人 + 文件登记”接入现场影像待收台。
            receipt = self._insert(K_RECEIPT, {
                "code": f"RC-{code}",
                "photo_code": code,
                "round_code": round_row["code"],
                "inspection_no": round_row["inspection_no"],
                "item_code": item["code"],
                "file_ref": file_ref,
                "file_registration": file_registration,
                "original_submitter_actor": operator["id"],   # 核收联只证明这个人的那张照片
                "original_submitter_name": operator["name"],
                "intake_actor": None,
                "receipt_status": "待核收",
                "seal_no": None,
                "sealed_at": None,
                "slip_status": "收讫联未入账",
                "slip_no": None,
                "posted_at": None,
                "posting_code": None,
                "created_at": stamp,
            })
            photo = self._update(K_PHOTO, photo["id"], receipt_code=receipt["code"])

        self._mirror_photo_to_photo_log(photo, item, grant, operator)
        return {
            "ok": True,
            "duplicated": False,
            "message": (
                f"影像 {code}（{photo['kind']}）已在 {round_row['inspection_no']} "
                f"{round_row.get('round_label') or round_row['code']} 补证项 {item['code']} 登记，"
                f"上传人 {operator['name']}，待核"
                + ("；原件已进入现场影像待收记录" if receipt else "（近景直传，无需另行核收原件）")
            ),
            "photo": photo,
            "receipt": receipt,
        }

    def _mirror_photo_to_photo_log(
        self, photo: dict[str, Any], item: dict[str, Any], grant: dict[str, Any], operator: dict[str, str]
    ) -> None:
        """把补证影像镜像到通用“现场影像”模块清单，便于两个入口看到同一条凭据。

        以登记编号（P 码）去重；镜像行携带补证链接字段供通用动作做只读校验。
        """
        if any(row.get("登记编号") == photo["code"] for row in store.rows("photo_log")):
            return
        with store.edit("photo_log"):
            rows = store.rows("photo_log")
            new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            rows.append({
                "id": new_id,
                "status": "待确认",
                "pending": True,
                "abnormal": False,
                "拍摄日期": photo.get("shot_date", today_text()),
                "拍摄部位": f"{photo['inspection_no']} / {photo['item_code']}",
                "影像描述": f"[{photo['code']}][{photo['kind']}] {photo.get('description', '')}",
                "存储位置": photo.get("file_ref", ""),
                "登记编号": photo["code"],
                "负责人": operator["name"],
                "附注": (
                    f"补证轮次={photo['round_code']}；补证项={photo['item_code']}；"
                    f"上传人={photo['uploader_actor']}；当前权限={grant['actor']}"
                ),
                # 补证链接（通用路由识别 + 动作只读校验使用）
                "工序编号": photo["inspection_no"],
                "补证轮次": photo["round_code"],
                "补证项编号": photo["item_code"],
                "影像编号": photo["code"],
                "上传人": photo["uploader_actor"],
                "补证来源": "影像归属交接",
            })

    # ---------- 2) 档案员开具影像归属移交记录（A 的 P16 项 → B） ----------
    def create_handover(
        self,
        *,
        actor: str | None,
        item_code: str,
        to_actor: str,
        inspection_no: str | None = None,
        round_code: str | None = None,
        from_actor: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        archivist = require_actor(actor)
        if archivist["role"] != "档案员":
            raise DomainError(f"只有档案员可以开具影像归属移交记录，{archivist['name']} 无权办理")
        item = self.get_item(item_code)
        round_row = self.get_round(
            inspection_no=inspection_no or item.get("inspection_no"),
            round_code=round_code or item.get("round_code"),
        )
        self._assert_round_open(round_row, "办理移交")
        if item.get("round_code") != round_row["code"]:
            raise DomainError(f"补证项 {item_code} 不属于轮次 {round_row['code']}")

        target = resolve_actor(to_actor)
        if target is None or target["role"] != "监理":
            raise DomainError("移交接收人必须是监理身份（监理B）")

        # 幂等优先：同一补证项、同一接收人的生效移交若已存在，
        # 无论重送时交出人字段怎么写（或当前权限已变更），都回原记录。
        requested_from = resolve_actor(from_actor) if from_actor else None
        existing = next(
            (
                h for h in self._rows(K_HANDOVER)
                if h.get("item_code") == item_code
                and h.get("round_code") == round_row["code"]
                and h.get("status") == "已生效"
                and h.get("to_actor") == target["id"]
                and (requested_from is None or h.get("from_actor") == requested_from["id"])
            ),
            None,
        )
        if existing is not None:
            return {
                "ok": True,
                "duplicated": True,
                "message": (
                    f"相同移交记录 {existing['code']} 已生效（{existing.get('from_name')} → "
                    f"{existing.get('to_name')}），重送不产生第二份本轮权限"
                ),
                "handover": copy.deepcopy(existing),
                "permission": self.permission_view(item),
            }

        grant = self.active_grant(item_code)
        if grant is None:
            raise DomainError(f"补证项 {item_code} 当前没有有效补证权限，无法移交")
        if requested_from is not None and requested_from["id"] != grant["actor"]:
            raise DomainError(
                f"移交交出人必须是当前权限人 {grant.get('actor_name')}，"
                f"不能把 {requested_from['name']} 名下的权限移交"
            )
        if target["id"] == grant["actor"]:
            raise DomainError(f"补证项 {item_code} 的当前权限人已是 {target['name']}，无需重复移交")

        stamp = now_text()
        photo_codes = [p["code"] for p in self._find_all(K_PHOTO, item_code=item_code, round_code=round_row["code"])]
        handover_seq = len(self._rows(K_HANDOVER)) + 1
        code = f"HY-{compact_today()}-{handover_seq:03d}"
        handover = self._insert(K_HANDOVER, {
            "code": code,
            "inspection_no": round_row["inspection_no"],
            "round_code": round_row["code"],
            "item_code": item_code,
            "item_title": item.get("title", ""),
            "archivist_actor": archivist["id"],
            "archivist_name": archivist["name"],
            "from_actor": grant["actor"],
            "from_name": grant.get("actor_name", grant["actor"]),
            "to_actor": target["id"],
            "to_name": target["name"],
            "scope": {"item_code": item_code, "photo_codes": photo_codes},
            "reason": reason or "影像归属交接：原监理不再办理该补证项本轮补证，由新监理接续",
            "status": "已生效",
            "created_at": stamp,
            "effective_at": stamp,
            "idempotency_key": f"HANDOVER:{round_row['code']}:{item_code}:{grant['actor']}->{target['id']}",
        })

        # 旧权限失效、新权限生效：每项始终只有一条有效 grant。
        old_grant = self._update(
            K_GRANT, grant["id"],
            status="已失效", ended_at=stamp,
            end_reason=f"影像归属移交 {code} 给 {target['name']}",
        )
        new_grant = self._insert(K_GRANT, {
            "code": self._next_code(K_GRANT, "GR-"),
            "inspection_no": round_row["inspection_no"],
            "round_code": round_row["code"],
            "item_code": item_code,
            "actor": target["id"],
            "actor_name": target["name"],
            "role": "补证责任人",
            "status": "有效",
            "source": f"移交记录 {code}",
            "handover_code": code,
            "granted_at": stamp,
            "ended_at": None,
            "end_reason": None,
        })
        self._update(K_ITEM, item["id"],
                     holder_actor=target["id"], holder_name=target["name"],
                     holder_source=f"移交记录 {code}", updated_at=stamp)

        return {
            "ok": True,
            "duplicated": False,
            "message": (
                f"影像归属移交 {code} 已生效：{item_code}（{item.get('title', '')}）本轮补证权限 "
                f"{old_grant.get('actor_name')} → {target['name']}；"
                f"工序验收补证列表已同步。移交范围仅限本补证项，同一工序其他补证项不变。"
            ),
            "handover": handover,
            "permission": self.permission_view(self.get_item(item_code)),
            "grant": new_grant,
        }

    # ---------- 3) 影像收件台核收并封存 A 预先登记的原件 ----------
    def receive_original(
        self,
        *,
        actor: str | None,
        photo_code: str | None = None,
        receipt_code: str | None = None,
        seal_no: str | None = None,
    ) -> dict[str, Any]:
        desk = require_actor(actor)
        if desk["role"] not in ("影像收件台", "档案员"):
            raise DomainError(f"原件核收封存由影像收件台办理，{desk['name']} 无权操作")
        receipt = self._find(K_RECEIPT, code=receipt_code) if receipt_code else self._find(K_RECEIPT, photo_code=photo_code)
        if receipt is None:
            raise DomainError("待收记录中找不到该影像的原件登记（可能未先做补证登记）")

        if receipt.get("receipt_status") == "已核收封存":
            return {
                "ok": True,
                "duplicated": True,
                "message": (
                    f"{receipt['photo_code']} 原件已由 {receipt.get('intake_actor_name') or '影像收件台'} "
                    f"核收封存（封签 {receipt.get('seal_no')}），重送核收不重复办理"
                ),
                "receipt": receipt,
                "photo": self._find(K_PHOTO, code=receipt["photo_code"]),
            }

        stamp = now_text()
        seal = seal_no or f"SEAL-{receipt['photo_code']}"
        updated = self._update(K_RECEIPT, receipt["id"],
                               receipt_status="已核收封存",
                               intake_actor=desk["id"], intake_actor_name=desk["name"],
                               seal_no=seal, sealed_at=stamp)
        photo = self._find(K_PHOTO, code=receipt["photo_code"])
        if photo is not None:
            self._update(K_PHOTO, photo["id"], seal_no=seal, sealed_at=stamp)
        # 关键：核收按登记时的提交人/文件登记接入，绝不改成当前操作人或新监理。
        return {
            "ok": True,
            "duplicated": False,
            "message": (
                f"现场影像已按文件登记 {receipt.get('file_registration')} 核收并封存 "
                f"{receipt['photo_code']} 原件（封签 {seal}）；"
                f"核收归属为原提交人 {receipt['original_submitter_name']}，"
                f"收讫联状态：{receipt['slip_status']}（尚未向工序验收入账）"
            ),
            "receipt": updated,
            "photo": self._find(K_PHOTO, code=receipt["photo_code"]),
        }

    # ---------- 4) 补传原件收讫联 → 工序验收入账（幂等） ----------
    def post_receipt_slip(
        self,
        *,
        actor: str | None,
        photo_code: str | None = None,
        receipt_code: str | None = None,
        slip_no: str | None = None,
        slip_ref: str = "",
    ) -> dict[str, Any]:
        operator = require_actor(actor)
        receipt = self._find(K_RECEIPT, code=receipt_code) if receipt_code else self._find(K_RECEIPT, photo_code=photo_code)
        if receipt is None:
            raise DomainError("找不到对应的原件核收记录，无法补传收讫联")
        if receipt.get("receipt_status") != "已核收封存":
            raise DomainError(f"{receipt['photo_code']} 原件尚未核收封存，不能补传收讫联入账")

        slip = (slip_no or f"SLIP-{receipt['photo_code']}").strip()
        # 同一收讫联编号已入账 → 直接回原台账，重复补传不记账、不重复算照片。
        existing_posting = None
        if receipt.get("posting_code"):
            existing_posting = self._find(K_POSTING, code=receipt["posting_code"])
        if existing_posting is None:
            existing_posting = self._find(K_POSTING, slip_no=slip)
        if existing_posting is not None:
            return {
                "ok": True,
                "duplicated": True,
                "message": (
                    f"原联 {slip} 已入账（台账 {existing_posting['code']}），重复补传沿用原入账记录；"
                    f"该收讫联只证明原提交人 {existing_posting.get('original_submitter_name')} "
                    f"的 {existing_posting['photo_code']} 照片"
                ),
                "posting": existing_posting,
                "receipt": self._find(K_RECEIPT, id=receipt["id"]),
            }

        stamp = now_text()
        posting_code = f"POST-{receipt['code']}"  # 一张原件收讫联对应一条台账，编号确定
        posting = self._insert(K_POSTING, {
            "code": posting_code,
            "receipt_code": receipt["code"],
            "photo_code": receipt["photo_code"],
            "round_code": receipt["round_code"],
            "inspection_no": receipt["inspection_no"],
            "item_code": receipt["item_code"],
            "ledger": "工序验收补证台账",
            "slip_no": slip,
            "slip_ref": slip_ref,
            "original_submitter_actor": receipt["original_submitter_actor"],
            "original_submitter_name": receipt["original_submitter_name"],
            "posted_by_actor": operator["id"],
            "posted_by_name": operator["name"],
            "posted_at": stamp,
            "kind": "原件收讫联入账",
        })
        updated_receipt = self._update(K_RECEIPT, receipt["id"],
                                       slip_status="收讫联已入账", slip_no=slip,
                                       posted_at=stamp, posting_code=posting_code)
        photo = self._find(K_PHOTO, code=receipt["photo_code"])
        if photo is not None:
            self._update(K_PHOTO, photo["id"], slip_posted=True, posting_code=posting_code)
        return {
            "ok": True,
            "duplicated": False,
            "message": (
                f"原件收讫联 {slip} 已向工序验收（{receipt['inspection_no']}）入账，台账 {posting_code}；"
                f"入账凭据归属原提交人 {receipt['original_submitter_name']} 的 {receipt['photo_code']}，"
                f"不改变上传人，也不恢复任何旧补证权限"
            ),
            "posting": posting,
            "receipt": updated_receipt,
        }

    # ---------- 5) B 从工序验收提交本轮签认 ----------
    def submit_signoff(
        self,
        *,
        actor: str | None,
        inspection_no: str = "I8",
        round_code: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        supervisor = require_actor(actor)
        if supervisor["role"] != "监理":
            raise DomainError("工序验收签认由监理提交")
        round_row = self.get_round(inspection_no=inspection_no, round_code=round_code)
        self._assert_round_open(round_row, "提交签认")
        grants = self._find_all(K_GRANT, round_code=round_row["code"], status="有效")
        if not any(g.get("actor") == supervisor["id"] for g in grants):
            raise DomainError(
                f"越权：{supervisor['name']} 在轮次 {round_row['code']} 没有有效补证权限，"
                f"不能从工序验收提交签认"
            )
        existing = self._find(K_SIGNOFF, round_code=round_row["code"], status="已提交签认")
        if existing is not None:
            return {
                "ok": True,
                "duplicated": True,
                "message": f"本轮签认已由 {existing.get('actor_name')} 提交（{existing['code']}），不重复签认",
                "signoff": existing,
            }
        reconciliation = self.reconcile_round(round_row["code"])
        stamp = now_text()
        signoff = self._insert(K_SIGNOFF, {
            "code": self._next_code(K_SIGNOFF, "SIGN-"),
            "inspection_no": round_row["inspection_no"],
            "round_code": round_row["code"],
            "actor": supervisor["id"],
            "actor_name": supervisor["name"],
            "status": "已提交签认",
            "note": note or "工序验收本轮补证签认（允许收讫联迟到后补传）",
            "submitted_at": stamp,
            "reconciliation": reconciliation,
        })
        self._update(K_ROUND, round_row["id"],
                     signoff_status="已提交签认", signoff_by=supervisor["id"],
                     signoff_by_name=supervisor["name"], signoff_at=stamp)
        return {
            "ok": True,
            "duplicated": False,
            "message": (
                f"{supervisor['name']} 已从工序验收提交 {round_row['inspection_no']} 本轮签认 "
                f"（{signoff['code']}）；签认时核对到本轮实际影像 {reconciliation['photo_count']} 张，"
                f"提交人分布：{reconciliation['by_submitter']}；未同步收讫联 "
                f"{len(reconciliation['unposted_slips'])} 份，可随后补传继续本轮"
            ),
            "signoff": signoff,
            "reconciliation": reconciliation,
        }

    # ---------- 6) 归档签认与原归档号只读快照 ----------
    def reconcile_round(self, round_code: str) -> dict[str, Any]:
        photos = self._find_all(K_PHOTO, round_code=round_code)
        receipts = self._find_all(K_RECEIPT, round_code=round_code)
        postings = self._find_all(K_POSTING, round_code=round_code)
        receipt_by_photo = {r["photo_code"]: r for r in receipts}
        used = []
        by_submitter: dict[str, int] = {}
        for p in sorted(photos, key=lambda x: x.get("code", "")):
            r = receipt_by_photo.get(p["code"])
            submitter = p.get("uploader_name", p.get("uploader_actor"))
            by_submitter[submitter] = by_submitter.get(submitter, 0) + 1
            used.append({
                "code": p["code"],
                "item_code": p.get("item_code"),
                "kind": p.get("kind"),
                "uploader_actor": p.get("uploader_actor"),
                "uploader_name": submitter,
                "check_status": p.get("check_status"),
                "adopted": bool(p.get("adopted", True)),
                "receipt_code": p.get("receipt_code"),
                "receipt_status": r.get("receipt_status") if r else "近景直传",
                "slip_status": r.get("slip_status") if r else "无需收讫联",
            })
        posted_photos = {p["photo_code"] for p in postings}
        unposted = [
            {"photo_code": r["photo_code"], "receipt_code": r["code"],
             "original_submitter": r.get("original_submitter_name"),
             "receipt_status": r.get("receipt_status")}
            for r in receipts if r.get("slip_status") != "收讫联已入账"
        ]
        return {
            "round_code": round_code,
            "photo_count": len(photos),
            "used_photos": used,
            "by_submitter": by_submitter,
            "sealed_originals": [
                {"photo_code": r["photo_code"], "seal_no": r.get("seal_no"),
                 "original_submitter": r.get("original_submitter_name")}
                for r in receipts if r.get("receipt_status") == "已核收封存"
            ],
            "posted_slips": [
                {"posting_code": p["code"], "photo_code": p["photo_code"], "slip_no": p.get("slip_no"),
                 "original_submitter": p.get("original_submitter_name")}
                for p in postings
            ],
            "unposted_slips": unposted,
            "posted_photo_codes": sorted(posted_photos),
        }

    def archive_round(
        self,
        *,
        actor: str | None,
        inspection_no: str = "I8",
        round_code: str | None = None,
        archive_no: str | None = None,
    ) -> dict[str, Any]:
        archivist = require_actor(actor)
        if archivist["role"] != "档案员":
            raise DomainError("归档签认由档案员办理")
        round_row = self.get_round(inspection_no=inspection_no, round_code=round_code)
        existing_archive = self._find(K_ARCHIVE, round_code=round_row["code"])
        if existing_archive is not None:
            return {
                "ok": True,
                "duplicated": True,
                "message": f"轮次 {round_row['code']} 已归档，归档号 {existing_archive['archive_no']}，按原归档号读取",
                "archive": existing_archive,
            }

        reconciliation = self.reconcile_round(round_row["code"])
        stamp = now_text()
        tag = round_row.get("archive_tag") or round_row["code"].replace(round_row["inspection_no"] + "-", "")
        same_tag = [a for a in self._rows(K_ARCHIVE) if a.get("archive_no", "").startswith(f"DA-{round_row['inspection_no']}-{tag}")]
        final_no = archive_no or f"DA-{round_row['inspection_no']}-{tag}-{len(same_tag) + 1:02d}"

        # 先把轮次置为已归档，再把“归档当时”的完整状态冻结进快照，
        # 保证按原归档号读到的 round.status / archive_no 与归档事实一致。
        self._update(K_ROUND, round_row["id"], status="已归档",
                     archived_at=stamp, archive_no=final_no)
        archived_round = self.get_round(round_code=round_row["code"])
        snapshot = {
            "archive_no": final_no,
            "inspection_no": round_row["inspection_no"],
            "round_code": round_row["code"],
            "archived_at": stamp,
            "archived_by": archivist["name"],
            "round": copy.deepcopy(archived_round),
            "items": self._find_all(K_ITEM, round_code=round_row["code"]),
            "grants": self._find_all(K_GRANT, round_code=round_row["code"]),
            "photos": self._find_all(K_PHOTO, round_code=round_row["code"]),
            "handovers": self._find_all(K_HANDOVER, round_code=round_row["code"]),
            "receipts": self._find_all(K_RECEIPT, round_code=round_row["code"]),
            "postings": self._find_all(K_POSTING, round_code=round_row["code"]),
            "signoffs": self._find_all(K_SIGNOFF, round_code=round_row["code"]),
            "reconciliation": reconciliation,
        }
        archive = self._insert(K_ARCHIVE, {
            "archive_no": final_no,
            "inspection_no": round_row["inspection_no"],
            "round_code": round_row["code"],
            "title": f"{round_row['inspection_no']} {round_row.get('round_label') or round_row['code']} 归档",
            "archived_by_actor": archivist["id"],
            "archived_by_name": archivist["name"],
            "archived_at": stamp,
            "status": "已归档",
            "photo_count": reconciliation["photo_count"],
            "submitters": reconciliation["by_submitter"],
            "snapshot": snapshot,
        })
        return {
            "ok": True,
            "duplicated": False,
            "message": (
                f"归档签认完成，原归档号 {final_no}；核对本轮实际影像 {reconciliation['photo_count']} 张，"
                f"提交人 {reconciliation['by_submitter']}。归档后仅能按该归档号读取当时文件"
            ),
            "archive": archive,
            "reconciliation": reconciliation,
        }

    # ---------- 查询：同一轮待办 / 看板 / 归档 ----------
    def round_todo(self, round_code: str) -> dict[str, Any]:
        round_row = self.get_round(round_code=round_code)
        items = self._find_all(K_ITEM, round_code=round_code)
        photos = self._find_all(K_PHOTO, round_code=round_code)
        receipts = self._find_all(K_RECEIPT, round_code=round_code)
        receipt_by_photo = {r["photo_code"]: r for r in receipts}
        permissions = [self.permission_view(item) for item in items]
        perm_by_item = {p["item_code"]: p for p in permissions}
        photo_views = []
        for p in sorted(photos, key=lambda x: x.get("code", "")):
            r = receipt_by_photo.get(p["code"])
            photo_views.append({
                **p,
                "check_status": p.get("check_status", "待核"),
                "receipt": (
                    {
                        "code": r["code"],
                        "receipt_status": r["receipt_status"],
                        "seal_no": r.get("seal_no"),
                        "slip_status": r["slip_status"],
                        "slip_no": r.get("slip_no"),
                        "original_submitter_actor": r["original_submitter_actor"],
                        "original_submitter_name": r["original_submitter_name"],
                        "file_registration": r.get("file_registration"),
                    } if r else None
                ),
                "current_permission": perm_by_item.get(p["item_code"]),
            })
        pending_receipts = [
            copy.deepcopy(r) for r in receipts if r.get("receipt_status") == "待核收"
        ]
        return {
            "round": round_row,
            "permissions": permissions,
            "grants": self._find_all(K_GRANT, round_code=round_code),
            "photos": photo_views,
            "pending_receipts": pending_receipts,
            "handovers": self._find_all(K_HANDOVER, round_code=round_code),
            "postings": self._find_all(K_POSTING, round_code=round_code),
            "signoffs": self._find_all(K_SIGNOFF, round_code=round_code),
        }

    def board(self, inspection_no: str = "I8", round_code: str | None = None) -> dict[str, Any]:
        round_row = self.get_round(inspection_no=inspection_no, round_code=round_code)
        todo = self.round_todo(round_row["code"])
        archives = self._find_all(K_ARCHIVE, inspection_no=round_row["inspection_no"])
        return {
            "inspection_no": round_row["inspection_no"],
            "round": round_row,
            "todo": todo,
            "items": [
                {**item, "permission": self.permission_view(item)}
                for item in self._find_all(K_ITEM, round_code=round_row["code"])
            ],
            "handovers": todo["handovers"],
            "receipts": self._find_all(K_RECEIPT, round_code=round_row["code"]),
            "postings": todo["postings"],
            "signoffs": todo["signoffs"],
            "archives": [
                {k: v for k, v in a.items() if k != "snapshot"} for a in archives
            ],
        }

    def list_archives(self, inspection_no: str | None = None) -> list[dict[str, Any]]:
        rows = self._rows(K_ARCHIVE)
        if inspection_no:
            rows = [a for a in rows if a.get("inspection_no") == inspection_no]
        return [{k: v for k, v in a.items() if k != "snapshot"} for a in rows]

    def get_archive(self, archive_no: str) -> dict[str, Any] | None:
        return self._find(K_ARCHIVE, archive_no=archive_no)

    def list_handovers(self, inspection_no: str | None = None, item_code: str | None = None) -> list[dict[str, Any]]:
        rows = self._rows(K_HANDOVER)
        if inspection_no:
            rows = [h for h in rows if h.get("inspection_no") == inspection_no]
        if item_code:
            rows = [h for h in rows if h.get("item_code") == item_code]
        return sorted(rows, key=lambda h: h.get("id", 0))

    # ---------- 通用模块入口（现场影像 / 工序验收）的权限桥接 ----------
    def submit_from_generic(
        self, module_key: str, values: dict[str, Any], actor: str | None
    ) -> dict[str, Any]:
        ctx = supplement_context(values)
        if ctx is None:
            raise DomainError("not-supplement-context")  # 调用方据此回退通用登记
        return self.register_photo(
            actor=actor,
            item_code=ctx["item_code"],
            inspection_no=ctx.get("inspection_no"),
            round_code=ctx.get("round_code"),
            code=str(values.get("影像编号") or values.get("P编号") or "").strip() or None,
            kind=str(values.get("影像种类") or values.get("类型") or "原件"),
            description=str(values.get("影像描述") or values.get("作业内容") or values.get("验收内容") or ""),
            file_ref=str(values.get("存储位置") or values.get("影像文件") or ""),
            shot_date=str(values.get("拍摄日期") or values.get("验收日期") or "").strip() or None,
            source_entry=module_key,
        )

    def assert_linked_action_allowed(
        self, module_key: str, entry: dict[str, Any], action: str, actor: str | None
    ) -> None:
        """通用模块对补证镜像行执行写动作前的只读校验。"""
        item_code = entry.get("补证项编号") or entry.get("item_code")
        if not item_code:
            return  # 普通模块记录，走原有业务规则
        operator = resolve_actor(actor)
        if operator is None:
            return  # 未声明身份的旧工作台操作保持原有行为
        grant = self.active_grant(str(item_code))
        if grant is None or grant["actor"] != operator["id"]:
            code = entry.get("影像编号") or entry.get("登记编号")
            raise DomainError(
                f"越权：移交生效后 {operator['name']} 对自己的旧登记 {code} 只有只读权限，"
                f"不能执行「{action}」（不能增添、替换或核销本轮影像）"
            )


handover_domain = HandoverDomain()
