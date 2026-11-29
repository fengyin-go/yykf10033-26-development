"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.application import ApplicationService
from app.services.risk_assess import RiskAssessService
from app.services.approval import ApprovalService
from app.services.contract import ContractService
from app.services.disburse import DisburseService
from app.services.repayment import RepaymentService
from app.services.collection import CollectionService
from app.services.collateral import CollateralService
from app.services.customer_profile import CustomerProfileService
from app.services.credit_line import CreditLineService
from app.services.review_report import ReviewReportService
from app.services.fee_mgmt import FeeMgmtService
from app.services.guarantee import GuaranteeService
from app.services.channel_mgmt import ChannelMgmtService
from app.services.product import ProductService
from app.services.early_settle import EarlySettleService
from app.services.overdue_penalty import OverduePenaltyService
from app.services.blacklist import BlacklistService
from app.services.report import ReportService
from app.services.internal_audit import InternalAuditService
from app.services.bank_message import BankMessageService

SERVICES: dict[str, BaseModuleService] = {
    "application": ApplicationService(),
    "risk_assess": RiskAssessService(),
    "approval": ApprovalService(),
    "contract": ContractService(),
    "disburse": DisburseService(),
    "repayment": RepaymentService(),
    "collection": CollectionService(),
    "collateral": CollateralService(),
    "customer_profile": CustomerProfileService(),
    "credit_line": CreditLineService(),
    "review_report": ReviewReportService(),
    "fee_mgmt": FeeMgmtService(),
    "guarantee": GuaranteeService(),
    "channel_mgmt": ChannelMgmtService(),
    "product": ProductService(),
    "early_settle": EarlySettleService(),
    "overdue_penalty": OverduePenaltyService(),
    "blacklist": BlacklistService(),
    "report": ReportService(),
    "internal_audit": InternalAuditService(),
    "bank_message": BankMessageService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
