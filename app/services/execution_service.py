from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any, Tuple
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_
import logging

from app.models.execution import (
    ExecutionTask, PropertyClue, ExecutionAction, ExecutionStatusHistory,
    ExecutionStatus, PropertyType
)
from app.models.judgment import Judgment, JudgmentStatus
from app.models.user import Judge, User, Department
from app.models.case import Case
from app.schemas.execution import (
    ExecutionTaskCreate, ExecutionTaskUpdate,
    PropertyClueCreate, PropertyClueUpdate, PropertyClueVerifyRequest,
    ExecutionActionCreate, ExecutionActionUpdate,
    ExecutionTaskAssignRequest, ExecutionJudgeMatchResult, ExecutionTaskAssignResult,
    PropertyDisposalRequest, ExecutionProgressUpdate,
    SuperviseRequest, SuperviseResponse, ExecutionStatisticsResponse
)
from app.core.config import settings

logger = logging.getLogger(__name__)

EXECUTION_DEADLINE_DAYS = 180
OVERDUE_ESCALATION_DAYS = 30

PROPERTY_TYPE_SPECIALTY_MAP = {
    PropertyType.BANK_ACCOUNT: ["银行存款", "金融", "资金"],
    PropertyType.REAL_ESTATE: ["房产", "不动产", "土地", "物业"],
    PropertyType.VEHICLE: ["车辆", "机动车", "交通"],
    PropertyType.SECURITIES: ["证券", "股票", "基金", "债券"],
    PropertyType.EQUITY: ["股权", "投资", "股东"],
    PropertyType.INTELLECTUAL_PROPERTY: ["知识产权", "专利", "商标", "著作权"],
    PropertyType.MACHINERY: ["设备", "机械", "资产"],
    PropertyType.INVENTORY: ["存货", "库存", "货物"],
    PropertyType.RECEIVABLES: ["债权", "应收账款", "到期债权"],
    PropertyType.OTHER: ["其他", "综合"]
}


class ExecutionService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def generate_execution_number(self) -> str:
        current_year = datetime.now().year
        stmt = (
            select(func.count(ExecutionTask.id))
            .where(func.extract('year', ExecutionTask.application_date) == current_year)
        )
        result = await self.db.execute(stmt)
        count = result.scalar() or 0
        sequence = count + 1
        return f"({current_year})执字第{sequence:06d}号"

    async def create_status_history(
        self,
        execution_task_id: int,
        old_status: Optional[ExecutionStatus],
        new_status: ExecutionStatus,
        changed_by: int,
        remarks: Optional[str] = None
    ):
        history = ExecutionStatusHistory(
            execution_task_id=execution_task_id,
            old_status=old_status.value if old_status else None,
            new_status=new_status.value,
            changed_by=changed_by,
            remarks=remarks
        )
        self.db.add(history)

    async def auto_generate_execution_tasks(self) -> List[ExecutionTask]:
        stmt = (
            select(Judgment)
            .where(
                and_(
                    Judgment.status == JudgmentStatus.EFFECTIVE.value,
                    Judgment.effective_date.isnot(None)
                )
            )
        )
        result = await self.db.execute(stmt)
        effective_judgments = result.scalars().all()

        created_tasks = []
        for judgment in effective_judgments:
            existing_stmt = select(ExecutionTask).where(
                ExecutionTask.case_id == judgment.case_id
            )
            existing_result = await self.db.execute(existing_stmt)
            existing_task = existing_result.scalar_one_or_none()

            if existing_task:
                continue

            case = await self.db.get(Case, judgment.case_id)
            if not case:
                continue

            try:
                task = await self.create_execution_task(
                    ExecutionTaskCreate(
                        case_id=judgment.case_id,
                        judgment_amount=judgment.disposition.get("amount", 0.0) if judgment.disposition else 0.0,
                        applicant=case.plaintiff or [],
                        respondent=case.defendant or [],
                        region=case.extra_data.get("region") if case.extra_data else None,
                        priority="normal",
                        difficulty_score=case.complexity_score,
                        metadata={
                            "judgment_id": judgment.id,
                            "judgment_number": judgment.judgment_number,
                            "effective_date": judgment.effective_date.isoformat() if judgment.effective_date else None,
                            "disposition": judgment.disposition
                        }
                    ),
                    created_by=1
                )
                created_tasks.append(task)
                logger.info(f"自动生成执行任务: case_id={judgment.case_id}, task_id={task.id}")
            except Exception as e:
                logger.error(f"生成执行任务失败: case_id={judgment.case_id}, error={str(e)}")
                continue

        await self.db.commit()
        return created_tasks

    async def create_execution_task(
        self,
        request: ExecutionTaskCreate,
        created_by: int
    ) -> ExecutionTask:
        execution_number = request.execution_number or await self.generate_execution_number()

        task = ExecutionTask(
            case_id=request.case_id,
            execution_number=execution_number,
            status=ExecutionStatus.PENDING.value,
            applicant=request.applicant,
            respondent=request.respondent,
            judgment_amount=request.judgment_amount,
            remaining_amount=request.judgment_amount,
            interest_amount=request.interest_amount if hasattr(request, 'interest_amount') else 0.0,
            court_fees=request.court_fees if hasattr(request, 'court_fees') else 0.0,
            execution_fees=request.execution_fees if hasattr(request, 'execution_fees') else 0.0,
            priority=request.priority,
            region=request.region,
            difficulty_score=request.difficulty_score,
            deadline=datetime.utcnow() + timedelta(days=EXECUTION_DEADLINE_DAYS),
            metadata=request.metadata or {}
        )

        self.db.add(task)
        await self.db.flush()

        await self.create_status_history(
            execution_task_id=task.id,
            old_status=None,
            new_status=ExecutionStatus.PENDING,
            changed_by=created_by,
            remarks="执行任务创建"
        )

        return task

    async def update_execution_task(
        self,
        task_id: int,
        request: ExecutionTaskUpdate,
        updated_by: int
    ) -> Optional[ExecutionTask]:
        task = await self.db.get(ExecutionTask, task_id)
        if not task:
            return None

        old_status = ExecutionStatus(task.status) if task.status else None

        update_data = request.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            if hasattr(task, key):
                setattr(task, key, value)

        if "status" in update_data and update_data["status"] != old_status:
            new_status = update_data["status"]
            await self.create_status_history(
                execution_task_id=task_id,
                old_status=old_status,
                new_status=new_status,
                changed_by=updated_by,
                remarks=request.notes or "状态变更"
            )

            if new_status == ExecutionStatus.IN_PROGRESS and not task.start_date:
                task.start_date = datetime.utcnow()

            if new_status == ExecutionStatus.COMPLETED and not task.completed_date:
                task.completed_date = datetime.utcnow()
                if task.start_date:
                    task.actual_days = (datetime.utcnow() - task.start_date).days

        if "executed_amount" in update_data:
            task.remaining_amount = task.judgment_amount - task.executed_amount

        return task

    async def get_execution_task_list(
        self,
        skip: int = 0,
        limit: int = 50,
        status: Optional[ExecutionStatus] = None,
        judge_id: Optional[int] = None,
        case_id: Optional[int] = None,
        is_overdue: Optional[bool] = None,
        is_escalated: Optional[bool] = None,
        region: Optional[str] = None,
        keyword: Optional[str] = None
    ) -> Tuple[int, List[ExecutionTask]]:
        stmt = select(ExecutionTask)
        conditions = []

        if status:
            conditions.append(ExecutionTask.status == status.value)
        if judge_id:
            conditions.append(ExecutionTask.judge_id == judge_id)
        if case_id:
            conditions.append(ExecutionTask.case_id == case_id)
        if is_overdue is not None:
            conditions.append(ExecutionTask.is_overdue == is_overdue)
        if is_escalated is not None:
            conditions.append(ExecutionTask.is_escalated == is_escalated)
        if region:
            conditions.append(ExecutionTask.region == region)
        if keyword:
            conditions.append(
                or_(
                    ExecutionTask.execution_number.ilike(f"%{keyword}%"),
                    ExecutionTask.notes.ilike(f"%{keyword}%")
                )
            )

        if conditions:
            stmt = stmt.where(and_(*conditions))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        count_result = await self.db.execute(count_stmt)
        total = count_result.scalar() or 0

        stmt = stmt.order_by(ExecutionTask.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        items = result.scalars().all()

        return total, items

    async def get_execution_task_detail(self, task_id: int) -> Optional[ExecutionTask]:
        return await self.db.get(ExecutionTask, task_id)

    async def get_available_execution_judges(
        self,
        region: Optional[str] = None,
        property_types: Optional[List[PropertyType]] = None
    ) -> List[Judge]:
        stmt = select(Judge).where(Judge.is_active == True)

        if region:
            stmt = stmt.join(Department).where(
                or_(
                    Department.name.ilike(f"%{region}%"),
                    func.array_to_string(Judge.specialties, ',').ilike(f"%{region}%")
                )
            )

        stmt = stmt.order_by(Judge.current_load.asc())
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def calculate_judge_execution_match_score(
        self,
        judge: Judge,
        request: ExecutionTaskAssignRequest
    ) -> Tuple[float, List[str], bool, List[str]]:
        score = 0.0
        reasons = []
        region_match = False
        property_type_match = []

        if request.region and judge.specialties:
            if any(request.region in s for s in judge.specialties):
                score += 25.0
                region_match = True
                reasons.append("执行区域匹配")

        if request.property_types and judge.specialties:
            for prop_type in request.property_types:
                keywords = PROPERTY_TYPE_SPECIALTY_MAP.get(prop_type, [])
                matched = False
                for keyword in keywords:
                    if any(keyword in s for s in judge.specialties):
                        matched = True
                        break
                if matched:
                    score += 15.0
                    property_type_match.append(prop_type.value)
                    reasons.append(f"财产类型匹配：{prop_type.value}")

        load_ratio = judge.current_load / max(judge.max_load, 1)
        if load_ratio < 0.3:
            score += 25.0
            reasons.append("当前负荷较低")
        elif load_ratio < 0.5:
            score += 20.0
            reasons.append("当前负荷适中")
        elif load_ratio < 0.7:
            score += 10.0
            reasons.append("当前负荷较高")
        else:
            score += 0.0
            reasons.append("当前负荷接近饱和")

        if request.difficulty_score >= 70:
            if judge.historical_case_count >= 200:
                score += 20.0
                reasons.append("资深法官，适合高难度案件")
            elif judge.historical_case_count >= 100:
                score += 15.0
                reasons.append("经验较丰富")
            else:
                score += 5.0
                reasons.append("经验相对较少")
        else:
            score += 10.0

        if request.priority in ["urgent", "emergency"]:
            if judge.average_closure_days < 60:
                score += 15.0
                reasons.append("结案速度快，适合紧急案件")
            elif judge.average_closure_days < 90:
                score += 10.0
                reasons.append("结案速度较快")
            else:
                score += 5.0
        else:
            score += 10.0

        score += (1.0 / max(judge.allocation_weight, 0.1)) * 10.0

        performance_bonus = min(judge.performance_score / 10.0, 10.0)
        score += performance_bonus
        if performance_bonus >= 8.0:
            reasons.append("绩效表现优秀")

        return round(score, 2), reasons, region_match, property_type_match

    async def assign_execution_judge(
        self,
        request: ExecutionTaskAssignRequest,
        assigned_by: int
    ) -> ExecutionTaskAssignResult:
        task = await self.db.get(ExecutionTask, request.execution_task_id)
        if not task:
            raise ValueError(f"执行任务 {request.execution_task_id} 不存在")

        if request.preferred_judge_id and not request.force_assignment:
            stmt = select(Judge).where(
                Judge.id == request.preferred_judge_id,
                Judge.is_active == True
            )
            result = await self.db.execute(stmt)
            preferred_judge = result.scalar_one_or_none()
            if preferred_judge:
                if preferred_judge.current_load >= preferred_judge.max_load:
                    if not request.force_assignment:
                        raise ValueError(f"指定法官当前案件已满（{preferred_judge.current_load}/{preferred_judge.max_load}）")

                score, reasons, region_match, prop_match = await self.calculate_judge_execution_match_score(
                    preferred_judge, request
                )

                user = await self.db.get(User, preferred_judge.user_id)

                return ExecutionTaskAssignResult(
                    judge_id=preferred_judge.id,
                    judge_name=user.full_name if user else "",
                    match_score=score,
                    assigned_by=assigned_by,
                    assigned_at=datetime.utcnow(),
                    assignment_reason=f"指定法官：{'；'.join(reasons)}"
                )

        available_judges = await self.get_available_execution_judges(
            region=request.region,
            property_types=request.property_types
        )

        if not available_judges:
            stmt = select(Judge).where(Judge.is_active == True).order_by(Judge.current_load.asc())
            result = await self.db.execute(stmt)
            available_judges = result.scalars().all()
            if not available_judges:
                raise ValueError("没有可用的执行法官")

        judge_scores = []
        for judge in available_judges:
            if judge.current_load >= judge.max_load and not request.force_assignment:
                continue
            score, reasons, region_match, prop_match = await self.calculate_judge_execution_match_score(
                judge, request
            )
            judge_scores.append((judge, score, reasons, region_match, prop_match))

        if not judge_scores:
            raise ValueError("所有法官均已满负荷，请启用强制分配")

        judge_scores.sort(key=lambda x: x[1], reverse=True)
        best_judge, best_score, best_reasons, region_match, prop_match = judge_scores[0]

        department = await self.db.get(Department, best_judge.department_id)
        user = await self.db.get(User, best_judge.user_id)

        return ExecutionTaskAssignResult(
            judge_id=best_judge.id,
            judge_name=user.full_name if user else "",
            match_score=best_score,
            assigned_by=assigned_by,
            assigned_at=datetime.utcnow(),
            assignment_reason="；".join(best_reasons)
        )

    async def assign_task_to_judge(
        self,
        task_id: int,
        judge_id: int,
        assigned_by: int,
        assignment_result: ExecutionTaskAssignResult
    ) -> Optional[ExecutionTask]:
        task = await self.db.get(ExecutionTask, task_id)
        if not task:
            return None

        judge = await self.db.get(Judge, judge_id)
        if not judge:
            return None

        old_status = ExecutionStatus(task.status) if task.status else None

        task.judge_id = judge_id
        task.assigned_by = assigned_by
        task.assigned_at = datetime.utcnow()
        task.assignment_reason = assignment_result.assignment_reason
        task.status = ExecutionStatus.ASSIGNED.value

        judge.current_load += 1

        await self.create_status_history(
            execution_task_id=task_id,
            old_status=old_status,
            new_status=ExecutionStatus.ASSIGNED,
            changed_by=assigned_by,
            remarks=f"分配执行法官：{assignment_result.judge_name}，分配理由：{assignment_result.assignment_reason}"
        )

        return task

    async def create_property_clue(
        self,
        request: PropertyClueCreate,
        created_by: int
    ) -> PropertyClue:
        task = await self.db.get(ExecutionTask, request.execution_task_id)
        if not task:
            raise ValueError(f"执行任务 {request.execution_task_id} 不存在")

        clue = PropertyClue(
            execution_task_id=request.execution_task_id,
            property_type=request.property_type.value,
            title=request.title,
            description=request.description,
            owner_name=request.owner_name,
            owner_id_card=request.owner_id_card,
            bank_name=request.bank_name,
            bank_account=request.bank_account,
            branch=request.branch,
            estimated_balance=request.estimated_balance,
            property_address=request.property_address,
            property_certificate=request.property_certificate,
            property_area=request.property_area,
            property_value=request.property_value,
            is_mortgaged=request.is_mortgaged,
            mortgagee=request.mortgagee,
            vehicle_plate=request.vehicle_plate,
            vehicle_type=request.vehicle_type,
            vehicle_value=request.vehicle_value,
            securities_account=request.securities_account,
            securities_type=request.securities_type,
            estimated_value=request.estimated_value,
            region=request.region,
            priority=request.priority,
            created_by=created_by,
            metadata=request.metadata or {}
        )

        self.db.add(clue)

        if task.status == ExecutionStatus.PENDING.value:
            task.status = ExecutionStatus.PROPERTY_DISCOVERY.value
            await self.create_status_history(
                execution_task_id=task.id,
                old_status=ExecutionStatus.PENDING,
                new_status=ExecutionStatus.PROPERTY_DISCOVERY,
                changed_by=created_by,
                remarks="发现财产线索，进入财产调查阶段"
            )

        return clue

    async def update_property_clue(
        self,
        clue_id: int,
        request: PropertyClueUpdate,
        updated_by: int
    ) -> Optional[PropertyClue]:
        clue = await self.db.get(PropertyClue, clue_id)
        if not clue:
            return None

        update_data = request.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            if hasattr(clue, key):
                setattr(clue, key, value)

        return clue

    async def verify_property_clue(
        self,
        clue_id: int,
        request: PropertyClueVerifyRequest,
        verified_by: int
    ) -> Optional[PropertyClue]:
        clue = await self.db.get(PropertyClue, clue_id)
        if not clue:
            return None

        clue.verification_status = request.verification_status
        clue.verification_notes = request.verification_notes
        clue.verified_by = verified_by
        clue.verified_at = datetime.utcnow()

        if request.verification_status == "invalid":
            clue.is_valid = False

        return clue

    async def get_property_clues(
        self,
        execution_task_id: Optional[int] = None,
        property_type: Optional[PropertyType] = None,
        verification_status: Optional[str] = None,
        is_valid: Optional[bool] = None,
        region: Optional[str] = None
    ) -> List[PropertyClue]:
        stmt = select(PropertyClue)
        conditions = []

        if execution_task_id:
            conditions.append(PropertyClue.execution_task_id == execution_task_id)
        if property_type:
            conditions.append(PropertyClue.property_type == property_type.value)
        if verification_status:
            conditions.append(PropertyClue.verification_status == verification_status)
        if is_valid is not None:
            conditions.append(PropertyClue.is_valid == is_valid)
        if region:
            conditions.append(PropertyClue.region == region)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        stmt = stmt.order_by(PropertyClue.priority.desc(), PropertyClue.created_at.desc())
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def dispose_property(
        self,
        request: PropertyDisposalRequest,
        executed_by: int
    ) -> ExecutionAction:
        clue = await self.db.get(PropertyClue, request.property_clue_id)
        if not clue:
            raise ValueError(f"财产线索 {request.property_clue_id} 不存在")

        if not clue.is_valid:
            raise ValueError("该财产线索已无效")

        task = await self.db.get(ExecutionTask, clue.execution_task_id)
        if not task:
            raise ValueError("关联的执行任务不存在")

        action = ExecutionAction(
            execution_task_id=clue.execution_task_id,
            property_clue_id=request.property_clue_id,
            action_type=request.action_type.value,
            title=request.title,
            description=request.description,
            amount_involved=request.amount_involved,
            executed_by=executed_by,
            documents=request.documents,
            status="pending"
        )

        self.db.add(action)
        await self.db.flush()

        if request.action_type.value == "freeze":
            task.status = ExecutionStatus.ASSET_FROZEN.value
            await self.create_status_history(
                execution_task_id=task.id,
                old_status=ExecutionStatus(task.status) if task.status else None,
                new_status=ExecutionStatus.ASSET_FROZEN,
                changed_by=executed_by,
                remarks=f"财产冻结：{clue.title}"
            )
        elif request.action_type.value == "auction":
            task.status = ExecutionStatus.AUCTION.value
            await self.create_status_history(
                execution_task_id=task.id,
                old_status=ExecutionStatus(task.status) if task.status else None,
                new_status=ExecutionStatus.AUCTION,
                changed_by=executed_by,
                remarks=f"启动拍卖：{clue.title}"
            )
        elif request.action_type.value == "distribution":
            task.status = ExecutionStatus.DISTRIBUTION.value
            await self.create_status_history(
                execution_task_id=task.id,
                old_status=ExecutionStatus(task.status) if task.status else None,
                new_status=ExecutionStatus.DISTRIBUTION,
                changed_by=executed_by,
                remarks=f"案款分配：{request.amount_involved}元"
            )

        return action

    async def create_execution_action(
        self,
        request: ExecutionActionCreate,
        executed_by: int
    ) -> ExecutionAction:
        task = await self.db.get(ExecutionTask, request.execution_task_id)
        if not task:
            raise ValueError(f"执行任务 {request.execution_task_id} 不存在")

        action = ExecutionAction(
            execution_task_id=request.execution_task_id,
            property_clue_id=request.property_clue_id,
            action_type=request.action_type,
            title=request.title,
            description=request.description,
            amount_involved=request.amount_involved,
            executed_by=executed_by,
            documents=request.documents,
            status="pending"
        )

        self.db.add(action)
        return action

    async def update_execution_action(
        self,
        action_id: int,
        request: ExecutionActionUpdate,
        updated_by: int
    ) -> Optional[ExecutionAction]:
        action = await self.db.get(ExecutionAction, action_id)
        if not action:
            return None

        update_data = request.model_dump(exclude_unset=True)
        for key, value in update_data.items():
            if hasattr(action, key):
                setattr(action, key, value)

        if request.status == "completed" and request.recovered_amount:
            task = await self.db.get(ExecutionTask, action.execution_task_id)
            if task:
                task.executed_amount += request.recovered_amount
                task.remaining_amount = task.judgment_amount - task.executed_amount

                if task.remaining_amount <= 0:
                    task.status = ExecutionStatus.COMPLETED.value
                    task.completed_date = datetime.utcnow()
                    if task.start_date:
                        task.actual_days = (datetime.utcnow() - task.start_date).days

                    judge = await self.db.get(Judge, task.judge_id)
                    if judge and judge.current_load > 0:
                        judge.current_load -= 1

                    await self.create_status_history(
                        execution_task_id=task.id,
                        old_status=ExecutionStatus(task.status) if task.status else None,
                        new_status=ExecutionStatus.COMPLETED,
                        changed_by=updated_by,
                        remarks="执行完毕，全部案款已执行到位"
                    )

        return action

    async def get_execution_actions(
        self,
        execution_task_id: Optional[int] = None,
        property_clue_id: Optional[int] = None,
        action_type: Optional[str] = None,
        status: Optional[str] = None
    ) -> List[ExecutionAction]:
        stmt = select(ExecutionAction)
        conditions = []

        if execution_task_id:
            conditions.append(ExecutionAction.execution_task_id == execution_task_id)
        if property_clue_id:
            conditions.append(ExecutionAction.property_clue_id == property_clue_id)
        if action_type:
            conditions.append(ExecutionAction.action_type == action_type)
        if status:
            conditions.append(ExecutionAction.status == status)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        stmt = stmt.order_by(ExecutionAction.action_date.desc())
        result = await self.db.execute(stmt)
        return result.scalars().all()

    async def update_execution_progress(
        self,
        task_id: int,
        request: ExecutionProgressUpdate,
        updated_by: int
    ) -> Optional[ExecutionTask]:
        task = await self.db.get(ExecutionTask, task_id)
        if not task:
            return None

        old_status = ExecutionStatus(task.status) if task.status else None

        if request.status != old_status:
            task.status = request.status.value

            if request.status == ExecutionStatus.IN_PROGRESS and not task.start_date:
                task.start_date = datetime.utcnow()

            if request.status == ExecutionStatus.COMPLETED and not task.completed_date:
                task.completed_date = datetime.utcnow()
                if task.start_date:
                    task.actual_days = (datetime.utcnow() - task.start_date).days

                judge = await self.db.get(Judge, task.judge_id)
                if judge and judge.current_load > 0:
                    judge.current_load -= 1

            await self.create_status_history(
                execution_task_id=task_id,
                old_status=old_status,
                new_status=request.status,
                changed_by=updated_by,
                remarks=request.remarks or request.progress_description
            )

        if request.remarks:
            if not task.notes:
                task.notes = request.remarks
            else:
                task.notes = f"{task.notes}\n{datetime.utcnow().strftime('%Y-%m-%d %H:%M')}: {request.remarks}"

        return task

    async def check_overdue_tasks(self) -> List[ExecutionTask]:
        now = datetime.utcnow()
        stmt = select(ExecutionTask).where(
            and_(
                ExecutionTask.deadline.isnot(None),
                ExecutionTask.deadline < now,
                ExecutionTask.status.notin_([
                    ExecutionStatus.COMPLETED.value,
                    ExecutionStatus.TERMINATED.value,
                    ExecutionStatus.SUSPENDED.value
                ]),
                ExecutionTask.is_overdue == False
            )
        )

        result = await self.db.execute(stmt)
        overdue_tasks = result.scalars().all()

        for task in overdue_tasks:
            task.is_overdue = True
            task.overdue_days = (now - task.deadline).days
            task.status = ExecutionStatus.OVERDUE.value

            await self.create_status_history(
                execution_task_id=task.id,
                old_status=ExecutionStatus(task.status) if task.status else None,
                new_status=ExecutionStatus.OVERDUE,
                changed_by=1,
                remarks=f"执行超期，已超期{task.overdue_days}天"
            )

            logger.warning(f"执行任务超期: task_id={task.id}, overdue_days={task.overdue_days}")

        await self.db.commit()
        return overdue_tasks

    async def escalate_overdue_tasks(self) -> List[ExecutionTask]:
        now = datetime.utcnow()
        stmt = select(ExecutionTask).where(
            and_(
                ExecutionTask.is_overdue == True,
                ExecutionTask.overdue_days >= OVERDUE_ESCALATION_DAYS,
                ExecutionTask.is_escalated == False,
                ExecutionTask.status.notin_([
                    ExecutionStatus.COMPLETED.value,
                    ExecutionStatus.TERMINATED.value,
                    ExecutionStatus.SUSPENDED.value
                ])
            )
        )

        result = await self.db.execute(stmt)
        escalate_tasks = result.scalars().all()

        director_stmt = select(User).join(User.roles).where(
            User.is_active == True
        )
        director_result = await self.db.execute(director_stmt)
        director = director_result.scalars().first()
        director_id = director.id if director else 1

        for task in escalate_tasks:
            task.is_escalated = True
            task.escalated_at = now
            task.escalated_to = director_id
            task.escalation_reason = f"执行超期{task.overdue_days}天，自动升级至执行局长督办"
            task.status = ExecutionStatus.ESCALATED.value

            await self.create_status_history(
                execution_task_id=task.id,
                old_status=ExecutionStatus.OVERDUE,
                new_status=ExecutionStatus.ESCALATED,
                changed_by=1,
                remarks=task.escalation_reason
            )

            logger.warning(f"执行任务升级督办: task_id={task.id}, overdue_days={task.overdue_days}")

        await self.db.commit()
        return escalate_tasks

    async def supervise_task(
        self,
        request: SuperviseRequest,
        supervised_by: int
    ) -> SuperviseResponse:
        task = await self.db.get(ExecutionTask, request.execution_task_id)
        if not task:
            raise ValueError(f"执行任务 {request.execution_task_id} 不存在")

        director_stmt = select(User).join(User.roles).where(
            User.is_active == True
        )
        director_result = await self.db.execute(director_stmt)
        director = director_result.scalars().first()
        director_id = director.id if director else 1

        task.is_escalated = True
        task.escalated_at = datetime.utcnow()
        task.escalated_to = director_id
        task.escalation_reason = request.reason

        await self.create_status_history(
            execution_task_id=task.id,
            old_status=ExecutionStatus(task.status) if task.status else None,
            new_status=ExecutionStatus.ESCALATED,
            changed_by=supervised_by,
            remarks=f"手动督办：{request.reason}"
        )

        director_user = await self.db.get(User, director_id)

        return SuperviseResponse(
            execution_task_id=task.id,
            is_escalated=True,
            escalated_at=task.escalated_at,
            escalated_to=director_id,
            escalated_to_name=director_user.full_name if director_user else None,
            escalation_reason=task.escalation_reason,
            deadline=request.deadline
        )

    async def get_statistics(self) -> ExecutionStatisticsResponse:
        stmt = select(func.count(ExecutionTask.id))
        total_result = await self.db.execute(stmt)
        total = total_result.scalar() or 0

        status_counts = {}
        for status in ExecutionStatus:
            count_stmt = select(func.count(ExecutionTask.id)).where(
                ExecutionTask.status == status.value
            )
            count_result = await self.db.execute(count_stmt)
            status_counts[status.value] = count_result.scalar() or 0

        overdue_stmt = select(func.count(ExecutionTask.id)).where(
            ExecutionTask.is_overdue == True
        )
        overdue_result = await self.db.execute(overdue_stmt)
        overdue = overdue_result.scalar() or 0

        escalated_stmt = select(func.count(ExecutionTask.id)).where(
            ExecutionTask.is_escalated == True
        )
        escalated_result = await self.db.execute(escalated_stmt)
        escalated = escalated_result.scalar() or 0

        amount_stmt = select(
            func.sum(ExecutionTask.judgment_amount),
            func.sum(ExecutionTask.executed_amount)
        )
        amount_result = await self.db.execute(amount_stmt)
        total_judgment, total_executed = amount_result.one()
        total_judgment = total_judgment or 0.0
        total_executed = total_executed or 0.0

        execution_rate = (total_executed / total_judgment * 100) if total_judgment > 0 else 0.0

        avg_days_stmt = select(func.avg(ExecutionTask.actual_days)).where(
            ExecutionTask.actual_days.isnot(None)
        )
        avg_days_result = await self.db.execute(avg_days_stmt)
        average_days = avg_days_result.scalar() or 0.0

        return ExecutionStatisticsResponse(
            total_tasks=total,
            pending_tasks=status_counts.get("pending", 0),
            in_progress_tasks=sum([
                status_counts.get("assigned", 0),
                status_counts.get("in_progress", 0),
                status_counts.get("property_discovery", 0),
                status_counts.get("asset_frozen", 0),
                status_counts.get("auction", 0),
                status_counts.get("distribution", 0)
            ]),
            completed_tasks=status_counts.get("completed", 0),
            overdue_tasks=overdue,
            escalated_tasks=escalated,
            total_judgment_amount=total_judgment,
            total_executed_amount=total_executed,
            execution_rate=round(execution_rate, 2),
            average_execution_days=round(average_days, 2)
        )

    async def get_status_history(self, task_id: int) -> List[ExecutionStatusHistory]:
        stmt = (
            select(ExecutionStatusHistory)
            .where(ExecutionStatusHistory.execution_task_id == task_id)
            .order_by(ExecutionStatusHistory.changed_at.desc())
        )
        result = await self.db.execute(stmt)
        return result.scalars().all()
