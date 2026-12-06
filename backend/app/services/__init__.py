"""领域服务注册表：通用资源路由按模块 key 分派到独立业务服务。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.aquafarm import AquafarmService
from app.services.water_test import WaterTestService
from app.services.feed_log import FeedLogService
from app.services.fry_batch import FryBatchService
from app.services.harvest import HarvestService
from app.services.equip_maint import EquipMaintService
from app.services.disease_ctrl import DiseaseCtrlService
from app.services.env_observe import EnvObserveService
from app.services.schedule import ScheduleService
from app.services.sale_contract import SaleContractService
from app.services.ship_schedule import ShipScheduleService
from app.services.env_assess import EnvAssessService
from app.services.trace_link import TraceLinkService
from app.services.patrol import PatrolService
from app.services.feed_purchase import FeedPurchaseService
from app.services.quality import QualityService
from app.services.sampling import (
    GateService,
    HandoverService,
    SamplingService,
    ScheduleTodoService,
)
from app.services.certificate import CertificateService
from app.services.parent_fish import ParentFishService
from app.services.cost_calc import CostCalcService
from app.services.audit_check import AuditCheckService

SERVICES: dict[str, BaseModuleService] = {
    "aquafarm": AquafarmService(),
    "water_test": WaterTestService(),
    "feed_log": FeedLogService(),
    "fry_batch": FryBatchService(),
    "harvest": HarvestService(),
    "equip_maint": EquipMaintService(),
    "disease_ctrl": DiseaseCtrlService(),
    "env_observe": EnvObserveService(),
    "schedule": ScheduleService(),
    "sale_contract": SaleContractService(),
    "ship_schedule": ShipScheduleService(),
    "env_assess": EnvAssessService(),
    "trace_link": TraceLinkService(),
    "patrol": PatrolService(),
    "feed_purchase": FeedPurchaseService(),
    "quality": QualityService(),
    "sampling": SamplingService(),
    "handover": HandoverService(),
    "gate": GateService(),
    "schedule_todo": ScheduleTodoService(),
    "certificate": CertificateService(),
    "parent_fish": ParentFishService(),
    "cost_calc": CostCalcService(),
    "audit_check": AuditCheckService(),
}


def service_for(module: str) -> BaseModuleService | None:
    return SERVICES.get(module)
