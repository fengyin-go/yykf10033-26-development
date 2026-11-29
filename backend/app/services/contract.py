"""合同签订领域服务：合同生效后自动生成还款计划，并承载已核账户证明。

旧合同生效时可能还没有已核收款账户。客户经理带来新的账户证明后，
通过「确认账户证明」把账户登记为合同项下的已核有效账户，并联动刷新
放款管理中同一笔待发款待办，使合同签订与放款管理共用同一处理依据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.disburse import ACC_VERIFIED


class ContractService(BaseModuleService):
    MODULE = "contract"
    ENTITY = "合同"
    OPERATION_TERM = "审核合同"
    LIST_FIELDS = [
        "关联申请", "合同编号", "借款金额", "年利率", "还款方式", "签约日期",
        "合同状态", "已核账户", "账户核验状态", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联申请", "合同编号", "借款金额"]
    STATUS_ORDER = ["草稿", "待审核", "已生效", "已结清"]
    ACTION_RULES = {
        "审核合同": "已生效",
        "退回修正": "草稿",
        "标记结清": "已结清",
        # 账户证明确认不改变合同主状态，只更新账户字段并联动放款待办。
        "确认账户证明": "已生效",
    }
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 已核账户/核验状态只能由「确认账户证明」流程产生，登记时忽略外部传入值。
        values = {k: v for k, v in values.items() if k not in ("已核账户", "账户核验状态")}
        entry, missing = super().create_entry(values)
        if entry is not None:
            entry["已核账户"] = ""
            entry["账户核验状态"] = "待确认"
        return entry, missing

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        if action == "确认账户证明":
            return self.confirm_account_proof(entry_id, values or {})

        result = super().run_action(entry_id, action)
        entry, msg = result
        if entry is not None and action == "审核合同":
            from app.services.data_flow import run_flow_for_action
            run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
        return result

    def confirm_account_proof(
        self, entry_id: int, values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"合同 {entry_id} 不存在或已归档"
        account = str(values.get("已核账户", "")).strip()
        if not account:
            return None, "账户证明缺少收款账户信息，不能确认"
        proof = str(values.get("备注说明", "")).strip() or "客户经理提交新账户证明"

        # 记录上一版账户，便于追溯；旧账户的在途核验结果由银行台账保留。
        previous = str(entry.get("已核账户", "")).strip()
        entry["已核账户"] = account
        entry["账户核验状态"] = ACC_VERIFIED
        entry["备注说明"] = (
            f"{entry.get('备注说明', '') or ''} "
            f"[{self._today()}] 确认账户证明，已核账户=「{account}」"
            + (f"，替换旧账户=「{previous}」" if previous and previous != account else "")
            + f"，证明依据：{proof}"
        ).strip()

        # 合同确认的账户证明驱动放款待办更新：同一合同的开放待办绑定新账户。
        from app.services import service_for
        disburse = service_for("disburse")
        updated = disburse.bind_confirmed_account(
            str(entry.get("合同编号", "")), account, proof=proof
        )
        return entry, (
            f"合同已确认已核有效账户「{account}」，并联动更新{len(updated)}笔放款待办；"
            "旧账户在途核验结果保留在银行台账"
        )

    @staticmethod
    def _today() -> str:
        import datetime as _dt
        return _dt.date.today().isoformat()
