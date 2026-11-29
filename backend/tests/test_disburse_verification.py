"""放款账户核验与恢复放款专项测试。

覆盖业务场景（与需求逐条对应）：

1. 放款登记校验收款账户必填；空值/待确认旧账户不能用于实际付款。
2. 账户核验失败生成「核验失败待补」待办，合同签订与放款管理共用同一笔待发款。
3. 银行台账严格区分「账户核验消息」与「已受理付款指令」两类凭据。
4. 银行迟到回执确认原操作仅为账户核验、没有实际付款后，从原办理窗口与
   新入口分别试发，核对同一合同当前款项只出账一次。
5. 恢复放款绑定本合同最新确认的已核账户，在途旧账户操作结果保留。
6. 重复点击恢复具有幂等性，不会二次出账。
7. 合同确认的账户证明驱动放款待办更新；付款前校验关联合同与已核账户。
8. 另一窗口不能对同一合同另开放款待办。
"""
from __future__ import annotations

import importlib
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app.seed as seed_mod
import app.store as store_mod


def _reload_store():
    importlib.reload(seed_mod)
    importlib.reload(store_mod)
    from app.store import store
    return store


def _run_tests():
    results = {"pass": 0, "fail": 0, "errors": []}

    def check(condition, msg):
        if condition:
            results["pass"] += 1
        else:
            results["fail"] += 1
            results["errors"].append(msg)
            print(f"  FAIL: {msg}")

    # ========== 场景一：老合同账户核验 -> 失败待补 -> 证明确认 -> 恢复放款 ==========
    print("=== 场景一：旧合同账户核验失败后凭新证明恢复，同一笔款只出账一次 ===")
    store = _reload_store()
    from app.services import service_for

    disburse_svc = service_for("disburse")
    contract_svc = service_for("contract")
    bank_svc = service_for("bank_message")

    # 种子里的旧合同 CONT-0009（合同id=9）已生效但无已核账户，
    # 放款单#9 已处于「核验失败待补」，银行台账#1 是失败的账户核验消息。
    contract9 = store.find("contract", 9)
    order9 = store.find("disburse", 9)
    check(contract9["status"] == "已生效", "前置：CONT-0009 为已生效旧合同")
    check(not str(contract9.get("已核账户", "")).strip(), "前置：旧合同没有已核账户")
    check(order9["status"] == "核验失败待补", "前置：放款单#9 处于核验失败待补")
    check(order9["账户核验状态"] == "核验失败", "前置：旧账户核验状态为核验失败")

    # --- 1. 未取得已核有效账户前，不能提交实际放款（空值/待确认旧账户都不行）---
    entry, msg = disburse_svc.run_action(9, "恢复放款", {"经办人员": "客户经理C"})
    check(entry is None, "无已核账户时恢复放款应被拒绝")
    check("已核有效账户" in msg, f"拒绝原因应指向已核账户缺失 (got {msg})")
    check(bank_svc.accepted_payment_count("CONT-0009") == 0, "拒绝时不得产生付款指令")

    # 空账户同样不能发起核验之外的付款路径
    empty_order, missing = disburse_svc.create_entry(
        {"关联合同": "CONT-0004", "放款金额": 10, "收款账户": "  "}
    )
    check(empty_order is None and "收款账户" in missing, "收款账户为空值时登记应失败并提示必填")

    # --- 2. 银行台账区分两类凭据：先看历史核验消息，确认没有付款指令 ---
    verify_msg = bank_svc.latest_verify(9)
    check(verify_msg is not None and verify_msg["消息类型"] == "账户核验", "台账保留原账户核验消息")
    check(verify_msg["是否实际付款"] == "否", "账户核验消息不应标记为实际付款")
    check(not bank_svc.has_accepted_payment(9), "原办理尝试没有给银行发过付款指令")

    # --- 3. 银行迟到回执：确认原操作仅为账户核验、没有实际付款 ---
    entry, msg = disburse_svc.run_action(9, "确认未付款")
    check(entry is not None and entry["status"] == "核验失败待补", "确认未付款后仍停留在待补待办")
    check(verify_msg["银行处理状态"] == "确认未付款", "核验消息处理结果更新为确认未付款")
    check(verify_msg["是否实际付款"] == "否", "确认未付款凭据明确标注无实际付款")

    # --- 4. 客户经理带来新账户证明：合同侧确认，驱动放款待办更新 ---
    new_account = "钱十-6230000000000001"
    entry, msg = contract_svc.run_action(
        9, "确认账户证明", {"已核账户": new_account, "备注说明": "客户临柜提交新银行卡证明"}
    )
    check(entry is not None and entry["已核账户"] == new_account, "合同已核账户更新为新证明账户")
    check(entry["账户核验状态"] == "已核有效", "合同账户状态变为已核有效")
    order9 = store.find("disburse", 9)
    check(order9["已核账户"] == new_account, "账户证明驱动放款待办绑定新账户")
    check(order9["status"] == "待审批", "放款待办由待补回到待审批可放款队列")

    # --- 5. 从原办理窗口恢复放款：应成功且只出账一次 ---
    entry, msg = disburse_svc.run_action(
        9, "恢复放款", {"经办人员": "客户经理C", "办理窗口": "原办理窗口"}
    )
    check(entry is not None and entry["status"] == "已放款", "原窗口恢复放款成功")
    check(entry["收款账户"] == new_account, "恢复时绑定本合同最新确认账户")
    check(bool(entry["付款指令流水号"]), "恢复成功应写入付款指令流水号")
    first_serial = entry["付款指令流水号"]
    check(bank_svc.accepted_payment_count("CONT-0009") == 1, "合同下付款指令恰好1条（出账一次）")

    # --- 6. 重复点击恢复：幂等，不二次出账 ---
    entry2, msg2 = disburse_svc.run_action(
        9, "恢复放款", {"经办人员": "客户经理C", "办理窗口": "原办理窗口"}
    )
    check(entry2 is not None, "重复恢复不应报错，返回原放款单")
    check("未重复出账" in msg2, f"重复恢复应提示幂等未重复出账 (got {msg2})")
    check(bank_svc.accepted_payment_count("CONT-0009") == 1, "重复恢复后付款指令仍为1条")
    check(entry2["付款指令流水号"] == first_serial, "重复恢复流水号保持不变")

    # --- 7. 另一窗口/新入口再试：不能另开新单，也不能再发款 ---
    another, missing = disburse_svc.create_entry(
        {"关联合同": "CONT-0009", "放款金额": 66.0, "收款账户": new_account}
    )
    check(another is None, "同一合同已出账后另一窗口不能另开放款单")
    check("不得重复登记" in (missing[0] if missing else ""), "应明确告知款项已出账不得重复登记")
    # 直接对原单再走一次恢复（模拟新入口指向同一待办）
    entry3, msg3 = disburse_svc.run_action(
        9, "恢复放款", {"经办人员": "客户经理D", "办理窗口": "新入口"}
    )
    check(bank_svc.accepted_payment_count("CONT-0009") == 1, "新入口试发后付款指令仍是1条")
    check("未重复出账" in msg3, "新入口试发应得到幂等提示")

    # --- 8. 在途旧账户操作结果保留，未被新流程覆盖 ---
    old_verify = bank_svc.latest_verify(9)
    check(old_verify["id"] == verify_msg["id"], "旧账户核验消息原样保留")
    check(old_verify["银行处理状态"] == "确认未付款", "旧核验处理结果保留为确认未付款")
    payment_msgs = [m for m in bank_svc.messages_for_contract("CONT-0009") if m["消息类型"] == "付款指令"]
    check(len(payment_msgs) == 1 and payment_msgs[0]["是否实际付款"] == "是", "付款指令与核验消息分属两类凭据")

    # ========== 场景二：全新合同走完整核验链路（含失败待补与重试入口）============
    print("=== 场景二：新登记放款单的核验失败待补、退补重试与出账 ===")
    store2 = _reload_store()
    d2 = service_for("disburse")
    c2 = service_for("contract")
    b2 = service_for("bank_message")

    # CONT-0003（合同id=3）已生效但没有任何放款记录、也没有已核账户字段，
    # 用它模拟「无已核账户的老合同」，验证待确认旧账户不能付款。
    contract3 = store2.find("contract", 3)
    check(contract3["status"] == "已生效", "前置：CONT-0003 为已生效合同")
    contract3["已核账户"] = ""
    contract3["账户核验状态"] = "待确认"

    order, missing = d2.create_entry(
        {"关联合同": "CONT-0003", "放款金额": 37.5, "收款账户": "客户-旧卡-0000"}
    )
    check(order is not None and not missing, "新放款单登记成功（收款账户必填已满足）")
    new_id = order["id"]
    check(order["账户核验状态"] == "待确认", "新登记账户初始为待确认，不自动视为已核")

    # 待确认账户直接恢复放款应被拦截
    blocked, bmsg = d2.run_action(new_id, "恢复放款", {"经办人员": "客户经理B"})
    check(blocked is None and "已核有效账户" in bmsg, "待确认旧账户不能用于实际付款")

    # 发起账户核验：只产生核验消息，不产生付款指令
    verifying, vmsg = d2.run_action(new_id, "发起账户核验", {"经办人员": "客户经理B"})
    check(verifying["status"] == "账户待核", "发起核验后放款单进入账户待核")
    check(b2.messages_for_disburse(new_id)[-1]["消息类型"] == "账户核验", "银行台账新增账户核验消息")
    check(b2.accepted_payment_count("CONT-0003") == 0, "账户核验阶段不得出现付款指令")

    # 银行迟到返回核验失败 -> 待补办理
    failed, fmsg = d2.run_action(new_id, "核验失败", {"银行流水号": "VRF-FAIL-01"})
    check(failed["status"] == "核验失败待补" and failed["abnormal"], "核验失败生成异常待补办理")
    check("待补" in fmsg, "失败提示应包含待补办理指引")

    # 同一合同在待补期间不能另开新单，必须回原待办续办
    dup, dup_missing = d2.create_entry(
        {"关联合同": "CONT-0003", "放款金额": 37.5, "收款账户": "客户-新卡-0001"}
    )
    check(dup is None, "待补期间另一窗口不能另开新单")
    check("原办理窗口续办" in (dup_missing[0] if dup_missing else ""), "应指引从原待办续办")

    # 合同确认新账户证明后，原待办被驱动更新；再恢复出账
    c2.run_action(3, "确认账户证明", {"已核账户": "客户-新卡-0001", "备注说明": "新银行卡证明"})
    resumed, rmsg = d2.run_action(
        new_id, "恢复放款", {"经办人员": "客户经理B", "办理窗口": "原办理窗口"}
    )
    check(resumed["status"] == "已放款", "凭新证明恢复放款成功")
    check(resumed["收款账户"] == "客户-新卡-0001", "出账账户为最新确认账户而非旧卡")
    check(b2.accepted_payment_count("CONT-0003") == 1, "该笔款项实际出账一次")
    # 旧的失败核验消息仍然保留
    history = b2.messages_for_disburse(new_id)
    check(any(m["银行处理状态"] == "核验失败" for m in history), "在途旧账户失败结果保留可查")

    # ========== 场景三：付款指令凭据不能被当作核验消息确认 ==========
    print("=== 场景三：两类银行凭据不可混淆 ===")
    store3 = _reload_store()
    b3 = service_for("bank_message")
    d3 = service_for("disburse")
    # 放款单#4 种子里已有一条「付款指令」已受理凭据
    pay_only = [m for m in b3.messages_for_disburse(4) if m["消息类型"] == "付款指令"]
    check(len(pay_only) == 1 and pay_only[0]["是否实际付款"] == "是", "付款指令凭据标记为实际付款")
    # 没有核验消息时，确认未付款应被拒绝，不能把付款指令说成核验
    bad, bad_msg = d3.run_action(4, "确认未付款")
    check(bad is None, "付款指令不能按账户核验消息确认未付款")

    # ========== 场景四：非生效合同与缺失合同的付款前校验 ==========
    print("=== 场景四：提交银行请求前校验关联合同与已核账户 ===")
    store4 = _reload_store()
    d4 = service_for("disburse")
    # 关联不到真实合同的登记应被拒绝
    ghost, ghost_missing = d4.create_entry(
        {"关联合同": "CONT-4040", "放款金额": 1, "收款账户": "x-0001"}
    )
    check(ghost is None and any("合同" in m for m in ghost_missing), "找不到关联合同时登记失败")

    # ========== 汇总 ==========
    print(f"\n{'='*50}")
    print(f"放款账户核验专项测试结果: {results['pass']} 通过, {results['fail']} 失败")
    if results["errors"]:
        for err in results["errors"]:
            print(f"  - {err}")
    return results


if __name__ == "__main__":
    results = _run_tests()
    sys.exit(1 if results["fail"] else 0)
