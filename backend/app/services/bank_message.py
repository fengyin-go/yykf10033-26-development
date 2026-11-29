"""银行指令台账领域服务。

银行侧存在两类必须严格区分、不能互相冒充的凭据：

* 账户核验消息（account_verify）：只向银行核验收款账户是否真实有效，
  银行返回的是核验回执，**不代表已经受理付款，更不会产生资金出账**。
* 付款指令（payment）：真正请求银行把款项划付到收款账户，银行受理后
  会形成付款凭据，同一笔放款最多只能存在一条已受理的付款指令。

台账只记录凭据本身及其处理结果，不参与放款单状态机；是否允许发付款指令
由放款服务（DisburseService）依据合同与已核账户状态判断。
"""
from __future__ import annotations

from typing import Any

import app.store as _store_mod
from app.services.base import BaseModuleService

# 银行消息类型：账户核验消息 vs 已受理付款指令
MSG_VERIFY = "账户核验"
MSG_PAYMENT = "付款指令"
MESSAGE_TYPES = (MSG_VERIFY, MSG_PAYMENT)

# 银行处理状态
BANK_PENDING = "银行待核"
BANK_VERIFY_FAIL = "核验失败"
BANK_VERIFY_PASS = "核验通过"
BANK_NO_PAYMENT = "确认未付款"
BANK_ACCEPTED = "付款已受理"


def _store():
    return _store_mod.store


class BankMessageService(BaseModuleService):
    MODULE = "bank_message"
    ENTITY = "银行指令"
    OPERATION_TERM = "登记回执"
    LIST_FIELDS = [
        "消息类型", "关联合同", "关联放款单", "收款账户", "请求金额",
        "银行流水号", "银行处理状态", "是否实际付款", "经办人员", "备注说明",
    ]
    REQUIRED_FIELDS = ["消息类型", "关联合同", "银行处理状态"]
    # 台账凭据由放款/核验服务自动登记，工作台不直接驱动状态流转，
    # 这里保留空动作表，通用动作接口会明确拒绝越权操作。
    STATUS_ORDER = [BANK_PENDING, BANK_VERIFY_FAIL, BANK_VERIFY_PASS, BANK_NO_PAYMENT, BANK_ACCEPTED]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    # ------------------------------------------------------------------
    # 台账写入：所有银行消息都从这里产生，保证两类凭据口径一致
    # ------------------------------------------------------------------
    def add_verify_request(
        self,
        *,
        contract_ref: str,
        disburse_id: int,
        account: str,
        operator: str,
        remark: str = "",
    ) -> dict[str, Any]:
        """登记一笔「只核验账户」的银行消息，初始为银行待核，不产生付款。"""
        rows = _store().rows(self.MODULE)
        entry = {
            "id": max((int(r.get("id", 0)) for r in rows), default=0) + 1,
            "status": BANK_PENDING,
            "pending": True,
            "abnormal": False,
            "消息类型": MSG_VERIFY,
            "关联合同": contract_ref,
            "关联放款单": disburse_id,
            "收款账户": account,
            "请求金额": 0,
            "银行流水号": "—",
            "银行处理状态": BANK_PENDING,
            "是否实际付款": "否",
            "经办人员": operator,
            "备注说明": remark or f"放款单#{disburse_id} 发起账户核验，仅核验账户不含付款",
        }
        rows.append(entry)
        return entry

    def add_payment_instruction(
        self,
        *,
        contract_ref: str,
        disburse_id: int,
        account: str,
        amount: Any,
        operator: str,
        remark: str = "",
    ) -> dict[str, Any]:
        """登记一笔真正的付款指令。调用方需先通过 has_accepted_payment 幂等校验。"""
        rows = _store().rows(self.MODULE)
        new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
        entry = {
            "id": new_id,
            "status": BANK_ACCEPTED,
            "pending": False,
            "abnormal": False,
            "消息类型": MSG_PAYMENT,
            "关联合同": contract_ref,
            "关联放款单": disburse_id,
            "收款账户": account,
            "请求金额": amount,
            "银行流水号": f"PAY-{disburse_id:04d}-{new_id}",
            "银行处理状态": BANK_ACCEPTED,
            "是否实际付款": "是",
            "经办人员": operator,
            "备注说明": remark or f"放款单#{disburse_id} 付款指令已被银行受理",
        }
        rows.append(entry)
        return entry

    # ------------------------------------------------------------------
    # 台账查询：供放款服务判断历史尝试到底有没有给银行发过款
    # ------------------------------------------------------------------
    def messages_for_disburse(self, disburse_id: int) -> list[dict[str, Any]]:
        return [
            row for row in _store().rows(self.MODULE)
            if int(row.get("关联放款单", 0) or 0) == disburse_id
        ]

    def messages_for_contract(self, contract_ref: str) -> list[dict[str, Any]]:
        return [
            row for row in _store().rows(self.MODULE)
            if row.get("关联合同") == contract_ref
        ]

    def has_accepted_payment(self, disburse_id: int) -> bool:
        """该放款单是否已经存在银行受理的付款指令（资金出账凭据）。"""
        return any(
            row.get("消息类型") == MSG_PAYMENT and row.get("银行处理状态") == BANK_ACCEPTED
            for row in self.messages_for_disburse(disburse_id)
        )

    def accepted_payment_count(self, contract_ref: str) -> int:
        """同一合同下已受理付款指令条数，用于核对一笔待发款只出账一次。"""
        return sum(
            1 for row in self.messages_for_contract(contract_ref)
            if row.get("消息类型") == MSG_PAYMENT and row.get("银行处理状态") == BANK_ACCEPTED
        )

    def latest_verify(self, disburse_id: int) -> dict[str, Any] | None:
        """该放款单最近一笔账户核验消息，保留在途旧账户操作的处理结果。"""
        verify_rows = [
            row for row in self.messages_for_disburse(disburse_id)
            if row.get("消息类型") == MSG_VERIFY
        ]
        return verify_rows[-1] if verify_rows else None
