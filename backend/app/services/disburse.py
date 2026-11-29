"""放款管理领域服务：收款账户核验、待补办理与恢复放款。

业务约束（与合同签订共用同一笔待发款依据）：

1. 放款登记仍强制校验收款账户必填，但填写的账户在通过银行核验前只是
   「待确认」状态，空值和待确认旧账户都不能用于实际付款。
2. 「发起账户核验」只向银行发送账户核验消息（见 bank_message 台账），
   本地保留同一笔放款待办；银行迟到返回核验失败时，放款单进入
   「核验失败待补」，给合同签订和放款管理留下退补与重试入口。
3. 恢复放款必须绑定本合同最新确认的已核有效账户；已经在途的旧账户
   核验消息原样保留处理结果，不删除、不覆盖。
4. 同一合同只允许存在一笔未出账的放款单，重复点击恢复、或从另一窗口
   另开新单，都不能让同一笔款项实际发出第二次（付款指令幂等）。
"""
from __future__ import annotations

import datetime as _dt
import re
from typing import Any

import app.store as _store_mod
from app.services.base import BaseModuleService
from app.services.bank_message import (
    BANK_NO_PAYMENT,
    BANK_PENDING,
    BANK_VERIFY_FAIL,
    BANK_VERIFY_PASS,
    MSG_PAYMENT,
    MSG_VERIFY,
    BankMessageService,
)

# 放款单上的账户核验状态
ACC_PENDING = "待确认"
ACC_VERIFYING = "核验中"
ACC_FAILED = "核验失败"
ACC_VERIFIED = "已核有效"

# 放款单状态
ST_DRAFT = "草稿"
ST_VERIFYING = "账户待核"
ST_NEED_SUPPLEMENT = "核验失败待补"
ST_WAIT_APPROVAL = "待审批"
ST_DISBURSED = "已放款"
ST_FROZEN = "已冻结"

# 终态：进入这些状态后不再作为可续办的开放待办
CLOSED_STATUSES = (ST_DISBURSED, ST_FROZEN)


def _today() -> str:
    return _dt.date.today().isoformat()


def _bank() -> BankMessageService:
    from app.services import service_for
    return service_for("bank_message")  # type: ignore[return-value]


def find_contract(contract_ref: str) -> dict[str, Any] | None:
    """按合同编号或「合同#id」形式定位合同。"""
    ref = str(contract_ref or "").strip()
    if not ref:
        return None
    rows = _store_mod.store.rows("contract")
    for row in rows:
        if row.get("合同编号") == ref:
            return row
    match = re.search(r"#(\d+)", ref)
    if match:
        target_id = int(match.group(1))
        for row in rows:
            if int(row.get("id", 0)) == target_id:
                return row
    for row in rows:
        number = str(row.get("合同编号", ""))
        if number and (number in ref or ref in number):
            return row
    return None


class DisburseService(BaseModuleService):
    MODULE = "disburse"
    ENTITY = "放款单"
    OPERATION_TERM = "审批放款"
    LIST_FIELDS = [
        "关联合同", "放款金额", "收款账户", "计划放款", "实际放款", "放款状态",
        "经办人员", "账户核验状态", "已核账户", "付款指令流水号", "备注说明",
    ]
    # 收款账户仍为登记必填；但「必填」不等于「可付款」，付款前还要过已核校验。
    REQUIRED_FIELDS = ["关联合同", "放款金额", "收款账户"]
    STATUS_ORDER = [ST_DRAFT, ST_VERIFYING, ST_NEED_SUPPLEMENT, ST_WAIT_APPROVAL, ST_DISBURSED, ST_FROZEN]
    # 通用动作映射仅作兜底；实际规则在 run_action 中逐条守卫。
    ACTION_RULES = {
        "审批放款": ST_DISBURSED,
        "冻结放款": ST_FROZEN,
        "执行放款": ST_WAIT_APPROVAL,
        "发起账户核验": ST_VERIFYING,
        "核验失败": ST_NEED_SUPPLEMENT,
        "核验通过": ST_WAIT_APPROVAL,
        "确认未付款": ST_NEED_SUPPLEMENT,
        "恢复放款": ST_DISBURSED,
    }
    NEGATIVE_ACTIONS = ["核验失败", "冻结放款"]

    # ------------------------------------------------------------------
    # 登记：收款账户必填 + 同一合同只保留一笔未出账待办
    # ------------------------------------------------------------------
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        contract_ref = str(values.get("关联合同", "")).strip()
        contract = find_contract(contract_ref)
        if contract is None:
            return None, ["关联合同（系统中找不到对应合同）"]

        # 同一合同当前款项只能有一笔开放待办：另一窗口不能另开，须回原待办续办。
        contract_rows = [
            row for row in _store_mod.store.rows(self.MODULE)
            if row.get("关联合同") == contract_ref
        ]
        open_row = next(
            (row for row in contract_rows if row.get("status") not in CLOSED_STATUSES), None
        )
        if open_row is not None:
            return None, [
                f"合同{contract_ref}已存在待发款待办（放款单#{open_row['id']}，状态：{open_row.get('status')}），"
                "请从原办理窗口续办，不能另开新单"
            ]
        paid_row = next(
            (row for row in contract_rows if _bank().has_accepted_payment(int(row["id"]))), None
        )
        if paid_row is not None:
            return None, [f"合同{contract_ref}款项已出账（放款单#{paid_row['id']}），不得重复登记"]

        rows = _store_mod.store.rows(self.MODULE)
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
        }
        entry.update({field: values.get(field) for field in self.LIST_FIELDS if field in values})
        entry["status"] = ST_DRAFT
        entry["pending"] = True
        entry["abnormal"] = False
        # 新登记账户只是填了值，尚未经过银行核验。
        entry["账户核验状态"] = ACC_PENDING
        entry["已核账户"] = ""
        entry["付款指令流水号"] = ""
        entry.setdefault("实际放款", "—")
        entry.setdefault("放款状态", "未提交")
        rows.append(entry)
        return entry, []

    # ------------------------------------------------------------------
    # 动作分派
    # ------------------------------------------------------------------
    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        if action == "发起账户核验":
            return self.start_verification(entry_id, str(values.get("经办人员", "")) or "放款经办")
        if action == "核验失败":
            return self.record_verify_failed(entry_id, str(values.get("银行流水号", "")))
        if action == "核验通过":
            return self.record_verify_passed(entry_id, str(values.get("已核账户", "")))
        if action == "确认未付款":
            return self.confirm_no_payment(entry_id)
        if action in ("恢复放款", "审批放款"):
            window = str(values.get("办理窗口", "原办理窗口")) or "原办理窗口"
            return self.resume_disbursement(
                entry_id, str(values.get("经办人员", "")) or "放款经办", window=window
            )
        if action == "执行放款":
            return self._move_to_approval(entry_id)
        if action == "冻结放款":
            return self._freeze(entry_id)
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    # ------------------------------------------------------------------
    # 账户核验：只发核验消息，绝不产生付款指令
    # ------------------------------------------------------------------
    def start_verification(self, entry_id: int, operator: str) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        account = str(entry.get("收款账户", "")).strip()
        if not account:
            return None, "收款账户为空，不能发起账户核验，请先补全账户信息"
        if entry.get("status") == ST_DISBURSED:
            return None, "放款单已出账，无需再发起账户核验"
        if entry.get("status") == ST_FROZEN:
            return None, "放款单已冻结，须先解冻才能发起账户核验"

        message = _bank().add_verify_request(
            contract_ref=str(entry.get("关联合同", "")),
            disburse_id=entry_id,
            account=account,
            operator=operator,
        )
        entry["status"] = ST_VERIFYING
        entry["pending"] = True
        entry["abnormal"] = False
        entry["账户核验状态"] = ACC_VERIFYING
        entry["放款状态"] = "账户核验中"
        entry["备注说明"] = (
            f"{entry.get('备注说明', '') or ''} 已向银行发起账户核验（台账#{message['id']}），"
            "该消息仅核验账户、不含付款指令"
        ).strip()
        return entry, f"已发起账户核验（银行台账#{message['id']}），本地待办保留，等待银行回执"

    def record_verify_failed(
        self, entry_id: int, receipt_no: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        latest = _bank().latest_verify(entry_id)
        if latest is None:
            return None, "没有在途的账户核验消息，不能登记核验失败，请先发起账户核验"
        latest["status"] = BANK_VERIFY_FAIL
        latest["pending"] = False
        latest["abnormal"] = True
        latest["银行处理状态"] = BANK_VERIFY_FAIL
        latest["是否实际付款"] = "否"
        if receipt_no:
            latest["银行流水号"] = receipt_no

        entry["status"] = ST_NEED_SUPPLEMENT
        entry["pending"] = True
        entry["abnormal"] = True
        entry["账户核验状态"] = ACC_FAILED
        entry["已核账户"] = ""
        entry["放款状态"] = "核验失败待补账户证明"
        return entry, (
            "账户核验失败，已生成待补办理：请补充新的账户证明；"
            "原核验消息保留在银行台账，未产生任何付款指令"
        )

    def record_verify_passed(
        self, entry_id: int, account: str = ""
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        latest = _bank().latest_verify(entry_id)
        if latest is None:
            return None, "没有账户核验消息，不能登记核验通过"
        verified_account = account.strip() or str(entry.get("收款账户", "")).strip()
        if not verified_account:
            return None, "已核账户为空，不能登记核验通过"

        latest["status"] = BANK_VERIFY_PASS
        latest["pending"] = False
        latest["abnormal"] = False
        latest["银行处理状态"] = BANK_VERIFY_PASS
        latest["是否实际付款"] = "否"
        latest["收款账户"] = verified_account

        entry["账户核验状态"] = ACC_VERIFIED
        entry["已核账户"] = verified_account
        self._sync_contract_account(entry, verified_account)
        if entry.get("status") != ST_DISBURSED:
            entry["status"] = ST_WAIT_APPROVAL
            entry["pending"] = True
            entry["abnormal"] = False
            entry["放款状态"] = "账户已核有效待放款"
        return entry, f"账户核验通过，已核账户「{verified_account}」可用于放款，待办已更新"

    def confirm_no_payment(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        """银行明确迟到回执：原操作仅是账户核验、没有实际付款。"""
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        latest = _bank().latest_verify(entry_id)
        if latest is None:
            return None, "没有账户核验消息可供确认"
        if latest.get("消息类型") != MSG_VERIFY:
            return None, "该笔银行消息是付款指令而非账户核验，不能按未付款确认"
        latest["status"] = BANK_NO_PAYMENT
        latest["pending"] = False
        latest["银行处理状态"] = BANK_NO_PAYMENT
        latest["是否实际付款"] = "否"
        # 放款单仍停留在待补状态，等待/绑定新的已核账户后才能恢复放款。
        if entry.get("status") not in CLOSED_STATUSES:
            entry["status"] = ST_NEED_SUPPLEMENT
            entry["pending"] = True
        return entry, (
            f"银行确认台账#{latest['id']}仅为账户核验、未发生实际付款；"
            "核验凭据已保留，可凭新账户证明恢复同一笔待发款"
        )

    # ------------------------------------------------------------------
    # 恢复放款：绑定合同最新已核账户 + 付款指令幂等
    # ------------------------------------------------------------------
    def resume_disbursement(
        self, entry_id: int, operator: str, *, window: str = "原办理窗口"
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        # 幂等：已经受理过付款指令的，重复点击/换窗口都不再出第二次账。
        if _bank().has_accepted_payment(entry_id):
            return entry, (
                f"放款单#{entry_id}的付款指令此前已被银行受理（流水号："
                f"{entry.get('付款指令流水号') or '已登记'}），本次恢复未重复出账"
            )

        contract_ref = str(entry.get("关联合同", ""))
        contract = find_contract(contract_ref)
        if contract is None:
            return None, f"关联合同{contract_ref}不存在，不能提交放款"
        if contract.get("status") != "已生效":
            return None, f"合同{contract_ref}状态为「{contract.get('status')}」，仅已生效合同可以放款"

        # 必须绑定本合同最新确认的已核有效账户；空值/待确认旧账户一律拦下。
        confirmed_account = str(contract.get("已核账户", "")).strip()
        account_status = str(contract.get("账户核验状态", "")).strip()
        if not confirmed_account:
            return None, "本合同尚无已核有效账户，不能提交实际放款；请先补充并核验账户证明"
        if account_status != ACC_VERIFIED:
            return None, f"合同账户状态为「{account_status or ACC_PENDING}」，仍待确认的旧账户不能用于付款"
        if str(entry.get("收款账户", "")).strip() == "":
            return None, "放款单收款账户为空值，不能用于付款"

        # 绑定最新确认账户（覆盖待确认旧账户），旧核验消息保留在台账不动。
        entry["收款账户"] = confirmed_account
        entry["已核账户"] = confirmed_account
        entry["账户核验状态"] = ACC_VERIFIED

        message = _bank().add_payment_instruction(
            contract_ref=contract_ref,
            disburse_id=entry_id,
            account=confirmed_account,
            amount=entry.get("放款金额"),
            operator=operator,
            remark=f"由{window}恢复放款，付款指令已受理；合同最新已核账户绑定",
        )
        entry["status"] = ST_DISBURSED
        entry["pending"] = False
        entry["abnormal"] = False
        entry["实际放款"] = _today()
        entry["放款状态"] = "已出账"
        entry["付款指令流水号"] = message["银行流水号"]
        return entry, (
            f"已绑定合同最新已核账户「{confirmed_account}」并提交付款指令，"
            f"银行流水号{message['银行流水号']}，款项实际出账一次（办理窗口：{window}）"
        )

    # ------------------------------------------------------------------
    # 合同确认账户证明后驱动放款待办更新
    # ------------------------------------------------------------------
    def bind_confirmed_account(
        self, contract_ref: str, confirmed_account: str, proof: str = ""
    ) -> list[dict[str, Any]]:
        """合同侧确认新账户证明时，同步刷新该合同下开放中的放款待办。"""
        updated: list[dict[str, Any]] = []
        for row in _store_mod.store.rows(self.MODULE):
            if row.get("关联合同") != contract_ref or row.get("status") in CLOSED_STATUSES:
                continue
            row["已核账户"] = confirmed_account
            row["账户核验状态"] = ACC_VERIFIED
            # 待补/待核中的待办被账户证明驱动回到可放款队列，历史核验消息保留。
            if row.get("status") in (ST_NEED_SUPPLEMENT, ST_VERIFYING, ST_DRAFT):
                row["status"] = ST_WAIT_APPROVAL
                row["pending"] = True
                row["abnormal"] = False
                row["放款状态"] = "账户证明已确认待放款"
            suffix = f"合同确认账户证明：{proof}" if proof else "合同确认账户证明"
            row["备注说明"] = f"{row.get('备注说明', '') or ''} {suffix}".strip()
            updated.append(row)
        return updated

    # ------------------------------------------------------------------
    # 旧动作保留，但同样受已核账户与付款幂等约束
    # ------------------------------------------------------------------
    def _move_to_approval(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if not str(entry.get("已核账户", "")).strip():
            return None, "账户尚未核验通过，不能提交审批；请先发起账户核验或确认账户证明"
        entry["status"] = ST_WAIT_APPROVAL
        entry["pending"] = True
        entry["放款状态"] = "账户已核有效待放款"
        return entry, "放款单已提交审批，账户核验状态：已核有效"

    def _freeze(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") == ST_DISBURSED:
            return None, "款项已出账，不能冻结放款单"
        entry["status"] = ST_FROZEN
        entry["pending"] = False
        entry["abnormal"] = True
        return entry, "放款单已冻结"

    # ------------------------------------------------------------------
    def _sync_contract_account(self, entry: dict[str, Any], confirmed_account: str) -> None:
        contract = find_contract(str(entry.get("关联合同", "")))
        if contract is None:
            return
        contract["已核账户"] = confirmed_account
        contract["账户核验状态"] = ACC_VERIFIED
