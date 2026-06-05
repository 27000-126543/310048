from datetime import datetime
from typing import Optional, List, Dict, Any, Tuple
import uuid
import re
import difflib
from collections import defaultdict

from sqlalchemy import and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.models.hearing import CourtRecord, CourtRecordReviewLog, Hearing
from app.models.case import Case
from app.schemas.court_record import (
    CourtRecordCreate, CourtRecordUpdate,
    ASRUploadRequest, ASRProcessingResponse,
    ComparisonRequest, ComparisonResult,
    DifferenceItem, DifferenceCategory, DifferenceSeverity,
    DifferenceHighlight, ASRSegment,
    ReviewRequest, FinalizeRequest,
    CourtRecordDetail, ReviewLogItem
)


class CourtRecordService:
    KEY_CATEGORY_PATTERNS = {
        DifferenceCategory.CLAIM: [
            r'诉讼请求', r'请求判令', r'请求法院', r'要求被告', r'我方请求',
            r'主张', r'诉讼请求如下', r'请求事项'
        ],
        DifferenceCategory.FACT_FINDING: [
            r'事实认定', r'经审理查明', r'本院查明', r'事实如下', r'上述事实',
            r'认定事实', r'查明的事实', r'事实清楚'
        ],
        DifferenceCategory.EVIDENCE_ADMISSION: [
            r'证据采信', r'本院认为', r'证据如下', r'质证意见', r'对证据',
            r'证据三性', r'真实性、合法性、关联性', r'不予采信', r'予以采信'
        ],
        DifferenceCategory.LAW_APPLICATION: [
            r'法律适用', r'依照', r'根据', r'《.*法》', r'第.*条',
            r'司法解释', r'适用法律', r'法律依据'
        ],
        DifferenceCategory.JUDGMENT_MAIN: [
            r'判决主文', r'判决如下', r'裁定如下', r'一、', r'二、', r'三、',
            r'驳回', r'维持', r'撤销', r'变更'
        ]
    }

    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_record(self, request: CourtRecordCreate) -> CourtRecord:
        case_stmt = select(Case).where(Case.id == request.case_id)
        case_result = await self.db.execute(case_stmt)
        case = case_result.scalar_one_or_none()
        if not case:
            raise ValueError(f"案件 {request.case_id} 不存在")

        hearing_stmt = select(Hearing).where(Hearing.id == request.hearing_id)
        hearing_result = await self.db.execute(hearing_stmt)
        hearing = hearing_result.scalar_one_or_none()
        if not hearing:
            raise ValueError(f"庭审 {request.hearing_id} 不存在")

        record = CourtRecord(
            case_id=request.case_id,
            hearing_id=request.hearing_id,
            record_type=request.record_type,
            status=request.status.value,
            participants=[p for p in (request.participants or [])]
        )

        self.db.add(record)
        await self.db.commit()
        await self.db.refresh(record)

        return record

    async def get_record(self, record_id: int) -> Optional[CourtRecord]:
        stmt = select(CourtRecord).where(CourtRecord.id == record_id)
        result = await self.db.execute(stmt)
        return result.scalar_one_or_none()

    async def get_record_detail(self, record_id: int) -> Optional[CourtRecordDetail]:
        record = await self.get_record(record_id)
        if not record:
            return None

        review_logs_stmt = select(CourtRecordReviewLog).where(
            CourtRecordReviewLog.court_record_id == record_id
        ).order_by(CourtRecordReviewLog.reviewed_at.desc())
        logs_result = await self.db.execute(review_logs_stmt)
        review_logs = logs_result.scalars().all()

        record_dict = {
            "id": record.id,
            "case_id": record.case_id,
            "hearing_id": record.hearing_id,
            "record_type": record.record_type,
            "status": record.status,
            "asr_text": record.asr_text,
            "asr_confidence": record.asr_confidence,
            "asr_segments": record.asr_segments,
            "manual_transcript": record.manual_transcript,
            "transcript_edited_by": record.transcript_edited_by,
            "transcript_edited_at": record.transcript_edited_at,
            "comparison_result": record.comparison_result,
            "difference_count": record.difference_count or 0,
            "differences": record.differences,
            "needs_review": record.needs_review or False,
            "reviewed_by": record.reviewed_by,
            "reviewed_at": record.reviewed_at,
            "review_notes": record.review_notes,
            "final_transcript": record.final_transcript,
            "finalized_by": record.finalized_by,
            "finalized_at": record.finalized_at,
            "audio_file_path": record.audio_file_path,
            "audio_duration_seconds": record.audio_duration_seconds,
            "recording_start_time": record.recording_start_time,
            "recording_end_time": record.recording_end_time,
            "participants": record.participants,
            "speaker_segments": record.speaker_segments,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "metadata": record.extra_data,
            "review_logs": [
                ReviewLogItem(
                    id=log.id,
                    reviewer_id=log.reviewer_id,
                    reviewed_at=log.reviewed_at,
                    review_action=log.review_action,
                    review_notes=log.review_notes,
                    changes_made=log.changes_made
                ) for log in review_logs
            ]
        }

        return CourtRecordDetail.model_validate(record_dict)

    async def list_records(
        self,
        case_id: Optional[int] = None,
        hearing_id: Optional[int] = None,
        status: Optional[str] = None,
        needs_review: Optional[bool] = None,
        skip: int = 0,
        limit: int = 100
    ) -> Tuple[int, List[Dict[str, Any]]]:
        stmt = select(CourtRecord)
        conditions = []

        if case_id:
            conditions.append(CourtRecord.case_id == case_id)
        if hearing_id:
            conditions.append(CourtRecord.hearing_id == hearing_id)
        if status:
            conditions.append(CourtRecord.status == status)
        if needs_review is not None:
            conditions.append(CourtRecord.needs_review == needs_review)

        if conditions:
            stmt = stmt.where(and_(*conditions))

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total_result = await self.db.execute(count_stmt)
        total = total_result.scalar()

        stmt = stmt.order_by(CourtRecord.created_at.desc()).offset(skip).limit(limit)
        result = await self.db.execute(stmt)
        records = result.scalars().all()

        items = []
        for record in records:
            hearing_stmt = select(Hearing).where(Hearing.id == record.hearing_id)
            hearing_result = await self.db.execute(hearing_stmt)
            hearing = hearing_result.scalar_one_or_none()

            case_stmt = select(Case).where(Case.id == record.case_id)
            case_result = await self.db.execute(case_stmt)
            case = case_result.scalar_one_or_none()

            items.append({
                "id": record.id,
                "case_id": record.case_id,
                "hearing_id": record.hearing_id,
                "record_type": record.record_type,
                "status": record.status,
                "difference_count": record.difference_count or 0,
                "needs_review": record.needs_review or False,
                "created_at": record.created_at,
                "updated_at": record.updated_at,
                "case_number": case.case_number if case else None,
                "hearing_type": hearing.hearing_type if hearing else None,
                "hearing_date": hearing.start_time if hearing else None
            })

        return total, items

    async def process_asr(self, request: ASRUploadRequest) -> ASRProcessingResponse:
        import time
        start_time = time.time()

        stmt = select(CourtRecord).where(CourtRecord.hearing_id == request.hearing_id)
        result = await self.db.execute(stmt)
        record = result.scalar_one_or_none()

        if not record:
            raise ValueError(f"未找到庭审 {request.hearing_id} 的庭审记录")

        record.status = "asr_processing"
        await self.db.commit()

        if request.asr_text:
            asr_text = request.asr_text
            asr_confidence = request.asr_confidence or 0.85
            asr_segments = request.asr_segments or []
        else:
            asr_text, asr_confidence, asr_segments = await self._simulate_asr(request)

        asr_segments_data = [s.model_dump(mode='json') for s in asr_segments]

        record.asr_text = asr_text
        record.asr_confidence = asr_confidence
        record.asr_segments = asr_segments_data
        record.audio_file_path = request.audio_file_path
        record.audio_duration_seconds = request.audio_duration_seconds
        record.recording_start_time = datetime.utcnow()
        record.status = "asr_completed"

        await self.db.commit()
        await self.db.refresh(record)

        processing_time = time.time() - start_time

        return ASRProcessingResponse(
            record_id=record.id,
            status=record.status,
            asr_text=asr_text,
            asr_confidence=asr_confidence,
            segment_count=len(asr_segments),
            processing_time=processing_time
        )

    async def _simulate_asr(self, request: ASRUploadRequest) -> Tuple[str, float, List[ASRSegment]]:
        mock_transcript = """
        审判长：现在开庭。首先核对当事人身份。
        原告：原告张三，男，1980年1月1日出生，汉族，住北京市朝阳区。
        被告：被告李四，男，1975年5月5日出生，汉族，住北京市海淀区。
        审判长：原告陈述诉讼请求。
        原告：诉讼请求如下：一、请求判令被告偿还借款本金人民币10万元；二、请求判令被告支付利息，按照年利率6%计算，自借款之日起至实际清偿之日止；三、请求判令本案诉讼费用由被告承担。
        审判长：被告答辩。
        被告：不同意原告的诉讼请求。第一，我已经还了5万元本金；第二，双方没有约定利息，不同意支付利息。
        审判长：现在进行法庭调查。原告举证。
        原告：证据一、借条一张，证明被告向原告借款10万元的事实；证据二、银行转账记录，证明原告已向被告交付借款。
        审判长：被告质证。
        被告：对借条的真实性认可，但借条上没有约定利息；对转账记录的真实性认可，但转账金额只有9.5万元，预先扣除了5000元利息。
        审判长：被告举证。
        被告：证据一、银行转账记录，证明我已向原告还款5万元。
        审判长：原告质证。
        原告：收到该5万元，但这是利息，不是本金。
        审判长：法庭辩论。原告发表辩论意见。
        原告：本案事实清楚，证据充分，被告应当偿还借款本金及利息。
        被告：已经偿还5万元本金，剩余本金应为5万元，且没有约定利息。
        审判长：法庭辩论终结，双方最后陈述。
        原告：坚持诉讼请求。
        被告：坚持答辩意见。
        审判长：现在休庭，合议庭评议后择日宣判。
        """

        lines = [line.strip() for line in mock_transcript.strip().split('\n') if line.strip()]
        segments = []
        current_time = 0.0

        for i, line in enumerate(lines):
            duration = len(line) * 0.2
            segments.append(ASRSegment(
                segment_id=i,
                start_time=current_time,
                end_time=current_time + duration,
                text=line,
                confidence=0.85 + (hash(line) % 15) / 100,
                speaker=line.split('：')[0] if '：' in line else '未知'
            ))
            current_time += duration

        asr_confidence = sum(s.confidence for s in segments) / len(segments)

        return mock_transcript, asr_confidence, segments

    async def update_transcript(
        self,
        record_id: int,
        transcript_text: str,
        edited_by: Optional[int] = None
    ) -> CourtRecord:
        record = await self.get_record(record_id)
        if not record:
            raise ValueError(f"庭审记录 {record_id} 不存在")

        record.manual_transcript = transcript_text
        record.transcript_edited_by = edited_by
        record.transcript_edited_at = datetime.utcnow()
        record.status = "transcribed"

        await self.db.commit()
        await self.db.refresh(record)

        return record

    async def compare_transcripts(self, request: ComparisonRequest) -> ComparisonResult:
        record = await self.get_record(request.record_id)
        if not record:
            raise ValueError(f"庭审记录 {request.record_id} 不存在")

        if not record.asr_text:
            raise ValueError("ASR文本不存在，请先上传ASR结果")

        if not record.manual_transcript:
            raise ValueError("人工笔录不存在，请先录入人工笔录")

        record.status = "comparing"
        await self.db.commit()

        comparison_result = await self._perform_comparison(
            record.asr_text,
            record.manual_transcript,
            request.auto_mark_key_differences,
            request.threshold
        )

        record.comparison_result = comparison_result.model_dump(mode='json')
        record.difference_count = comparison_result.total_differences
        record.differences = [d.model_dump(mode='json') for d in comparison_result.differences]
        record.needs_review = comparison_result.needs_manual_review

        if comparison_result.needs_manual_review:
            record.status = "needs_review"
            await self._notify_clerk_for_review(record)
        else:
            record.status = "comparison_completed"

        await self.db.commit()
        await self.db.refresh(record)

        return comparison_result

    async def _perform_comparison(
        self,
        asr_text: str,
        transcript_text: str,
        auto_mark_key: bool,
        threshold: float
    ) -> ComparisonResult:
        asr_sentences = self._split_sentences(asr_text)
        transcript_sentences = self._split_sentences(transcript_text)

        differences: List[DifferenceItem] = []
        similarities: List[Dict[str, Any]] = []

        category_breakdown = defaultdict(int)
        severity_breakdown = defaultdict(int)
        key_difference_count = 0

        asr_idx = 0
        transcript_idx = 0

        while asr_idx < len(asr_sentences) and transcript_idx < len(transcript_sentences):
            asr_sent = asr_sentences[asr_idx]
            transcript_sent = transcript_sentences[transcript_idx]

            similarity = difflib.SequenceMatcher(None, asr_sent, transcript_sent).ratio()

            if similarity >= threshold:
                similarities.append({
                    "asr_sentence": asr_sent,
                    "transcript_sentence": transcript_sent,
                    "similarity": similarity
                })
                asr_idx += 1
                transcript_idx += 1
            else:
                category = self._classify_difference(asr_sent, transcript_sent)
                severity = self._assess_severity(asr_sent, transcript_sent, category)

                is_key = auto_mark_key and category in [
                    DifferenceCategory.CLAIM,
                    DifferenceCategory.FACT_FINDING,
                    DifferenceCategory.EVIDENCE_ADMISSION,
                    DifferenceCategory.LAW_APPLICATION,
                    DifferenceCategory.JUDGMENT_MAIN
                ]

                if is_key:
                    key_difference_count += 1

                asr_start = asr_text.find(asr_sent)
                transcript_start = transcript_text.find(transcript_sent)

                highlight = DifferenceHighlight(
                    asr_start=asr_start,
                    asr_end=asr_start + len(asr_sent),
                    transcript_start=transcript_start,
                    transcript_end=transcript_start + len(transcript_sent),
                    asr_text=asr_sent,
                    transcript_text=transcript_sent
                )

                difference_id = str(uuid.uuid4())
                difference = DifferenceItem(
                    id=difference_id,
                    category=category,
                    severity=severity,
                    description=self._generate_difference_description(asr_sent, transcript_sent, category),
                    asr_text=asr_sent,
                    transcript_text=transcript_sent,
                    highlight=highlight,
                    context_before=self._get_context(asr_text, asr_start, 50, before=True),
                    context_after=self._get_context(asr_text, asr_start + len(asr_sent), 50, before=False),
                    is_key_difference=is_key
                )

                differences.append(difference)
                category_breakdown[category] += 1
                severity_breakdown[severity] += 1

                asr_idx += 1
                transcript_idx += 1

        while asr_idx < len(asr_sentences):
            asr_sent = asr_sentences[asr_idx]
            category = self._classify_difference(asr_sent, "")
            severity = DifferenceSeverity.MINOR

            asr_start = asr_text.find(asr_sent)
            highlight = DifferenceHighlight(
                asr_start=asr_start,
                asr_end=asr_start + len(asr_sent),
                transcript_start=0,
                transcript_end=0,
                asr_text=asr_sent,
                transcript_text=""
            )

            difference_id = str(uuid.uuid4())
            differences.append(DifferenceItem(
                id=difference_id,
                category=category,
                severity=severity,
                description="ASR中存在人工笔录中没有的内容",
                asr_text=asr_sent,
                transcript_text="",
                highlight=highlight,
                is_key_difference=False
            ))
            category_breakdown[category] += 1
            severity_breakdown[severity] += 1
            asr_idx += 1

        while transcript_idx < len(transcript_sentences):
            transcript_sent = transcript_sentences[transcript_idx]
            category = self._classify_difference("", transcript_sent)
            severity = DifferenceSeverity.MINOR

            transcript_start = transcript_text.find(transcript_sent)
            highlight = DifferenceHighlight(
                asr_start=0,
                asr_end=0,
                transcript_start=transcript_start,
                transcript_end=transcript_start + len(transcript_sent),
                asr_text="",
                transcript_text=transcript_sent
            )

            difference_id = str(uuid.uuid4())
            differences.append(DifferenceItem(
                id=difference_id,
                category=category,
                severity=severity,
                description="人工笔录中存在ASR中没有的内容",
                asr_text="",
                transcript_text=transcript_sent,
                highlight=highlight,
                is_key_difference=False
            ))
            category_breakdown[category] += 1
            severity_breakdown[severity] += 1
            transcript_idx += 1

        total_chars = max(len(asr_text), len(transcript_text))
        diff_chars = sum(len(d.asr_text) + len(d.transcript_text) for d in differences) / 2
        overall_similarity = max(0, 1 - diff_chars / total_chars) if total_chars > 0 else 1.0

        total_differences = len(differences)
        needs_review = total_differences > 5 or key_difference_count > 0

        review_reason = None
        if needs_review:
            reasons = []
            if total_differences > 5:
                reasons.append(f"差异数量为{total_differences}处，超过5处阈值")
            if key_difference_count > 0:
                reasons.append(f"存在{key_difference_count}处关键内容差异")
            review_reason = "；".join(reasons)

        return ComparisonResult(
            total_differences=total_differences,
            key_difference_count=key_difference_count,
            category_breakdown=dict(category_breakdown),
            severity_breakdown=dict(severity_breakdown),
            similarities=similarities,
            differences=differences,
            overall_similarity=round(overall_similarity, 4),
            needs_manual_review=needs_review,
            review_reason=review_reason
        )

    def _split_sentences(self, text: str) -> List[str]:
        sentences = re.split(r'[。！？；\n]', text)
        return [s.strip() for s in sentences if s.strip()]

    def _classify_difference(self, asr_text: str, transcript_text: str) -> DifferenceCategory:
        combined_text = (asr_text or "") + (transcript_text or "")

        for category, patterns in self.KEY_CATEGORY_PATTERNS.items():
            for pattern in patterns:
                if re.search(pattern, combined_text):
                    return category

        return DifferenceCategory.OTHER

    def _assess_severity(
        self,
        asr_text: str,
        transcript_text: str,
        category: DifferenceCategory
    ) -> DifferenceSeverity:
        if category in [
            DifferenceCategory.CLAIM,
            DifferenceCategory.FACT_FINDING,
            DifferenceCategory.EVIDENCE_ADMISSION,
            DifferenceCategory.LAW_APPLICATION,
            DifferenceCategory.JUDGMENT_MAIN
        ]:
            similarity = difflib.SequenceMatcher(None, asr_text, transcript_text).ratio()
            if similarity < 0.3:
                return DifferenceSeverity.CRITICAL
            elif similarity < 0.5:
                return DifferenceSeverity.MAJOR
            elif similarity < 0.7:
                return DifferenceSeverity.MODERATE
            else:
                return DifferenceSeverity.MINOR

        num_pattern = r'\d+(\.\d+)?[万元元块]?'
        asr_nums = re.findall(num_pattern, asr_text)
        transcript_nums = re.findall(num_pattern, transcript_text)
        if asr_nums != transcript_nums and (asr_nums or transcript_nums):
            return DifferenceSeverity.MAJOR

        name_pattern = r'[\u4e00-\u9fa5]{2,4}(?:先生|女士|同志)?'
        asr_names = set(re.findall(name_pattern, asr_text))
        transcript_names = set(re.findall(name_pattern, transcript_text))
        if asr_names != transcript_names:
            return DifferenceSeverity.MODERATE

        similarity = difflib.SequenceMatcher(None, asr_text, transcript_text).ratio()
        if similarity < 0.3:
            return DifferenceSeverity.MAJOR
        elif similarity < 0.6:
            return DifferenceSeverity.MODERATE
        else:
            return DifferenceSeverity.MINOR

    def _generate_difference_description(
        self,
        asr_text: str,
        transcript_text: str,
        category: DifferenceCategory
    ) -> str:
        category_names = {
            DifferenceCategory.CLAIM: "诉讼请求",
            DifferenceCategory.FACT_FINDING: "事实认定",
            DifferenceCategory.EVIDENCE_ADMISSION: "证据采信",
            DifferenceCategory.LAW_APPLICATION: "法律适用",
            DifferenceCategory.JUDGMENT_MAIN: "判决主文",
            DifferenceCategory.OTHER: "其他内容"
        }

        if not asr_text:
            return f"{category_names[category]}：ASR中缺失该内容"
        if not transcript_text:
            return f"{category_names[category]}：人工笔录中新增该内容"

        similarity = difflib.SequenceMatcher(None, asr_text, transcript_text).ratio()
        return f"{category_names[category]}：文本内容不一致，相似度{round(similarity * 100, 1)}%"

    def _get_context(
        self,
        full_text: str,
        position: int,
        context_length: int,
        before: bool
    ) -> str:
        if before:
            start = max(0, position - context_length)
            return full_text[start:position]
        else:
            end = min(len(full_text), position + context_length)
            return full_text[position:end]

    async def _notify_clerk_for_review(self, record: CourtRecord) -> None:
        hearing_stmt = select(Hearing).where(Hearing.id == record.hearing_id)
        hearing_result = await self.db.execute(hearing_stmt)
        hearing = hearing_result.scalar_one_or_none()

        case_stmt = select(Case).where(Case.id == record.case_id)
        case_result = await self.db.execute(case_stmt)
        case = case_result.scalar_one_or_none()

        case_number = case.case_number if case else "未知案件"
        hearing_type = hearing.hearing_type if hearing else "未知庭审"

        notification_data = {
            "type": "court_record_review_required",
            "record_id": record.id,
            "case_number": case_number,
            "hearing_type": hearing_type,
            "difference_count": record.difference_count,
            "key_difference_count": record.comparison_result.get("key_difference_count", 0) if record.comparison_result else 0,
            "message": f"案件【{case_number}】的{hearing_type}笔录存在{record.difference_count}处差异，需要人工复核"
        }

        if record.extra_data is None:
            record.extra_data = {}
        record.extra_data["review_notifications"] = record.extra_data.get("review_notifications", [])
        record.extra_data["review_notifications"].append({
            "sent_at": datetime.utcnow().isoformat(),
            "notification": notification_data
        })

    async def process_review(self, request: ReviewRequest) -> CourtRecord:
        record = await self.get_record(request.record_id)
        if not record:
            raise ValueError(f"庭审记录 {request.record_id} 不存在")

        if record.status != "needs_review":
            raise ValueError("该记录当前不需要复核")

        record.status = "reviewing"
        await self.db.commit()

        changes_made = {}

        if request.accepted_changes:
            changes_made["accepted_changes"] = request.accepted_changes
        if request.rejected_changes:
            changes_made["rejected_changes"] = request.rejected_changes
        if request.manual_corrections:
            changes_made["manual_corrections"] = request.manual_corrections
            if not record.manual_transcript:
                record.manual_transcript = ""
            for old_text, new_text in request.manual_corrections.items():
                record.manual_transcript = record.manual_transcript.replace(old_text, new_text)

        review_log = CourtRecordReviewLog(
            court_record_id=record.id,
            reviewer_id=request.reviewer_id,
            reviewed_at=datetime.utcnow(),
            review_action="review_completed",
            review_notes=request.review_notes,
            changes_made=changes_made
        )
        self.db.add(review_log)

        record.reviewed_by = request.reviewer_id
        record.reviewed_at = datetime.utcnow()
        record.review_notes = request.review_notes
        record.needs_review = False
        record.status = "reviewed"

        await self.db.commit()
        await self.db.refresh(record)

        return record

    async def finalize_record(self, request: FinalizeRequest) -> CourtRecord:
        record = await self.get_record(request.record_id)
        if not record:
            raise ValueError(f"庭审记录 {request.record_id} 不存在")

        if record.needs_review:
            raise ValueError("存在未处理的差异，请先完成复核")

        if not record.manual_transcript and not record.asr_text:
            raise ValueError("没有可用的笔录内容")

        record.status = "finalizing"
        await self.db.commit()

        final_transcript = record.manual_transcript or record.asr_text

        if request.final_notes:
            final_transcript += f"\n\n【定稿备注】{request.final_notes}"

        review_log = CourtRecordReviewLog(
            court_record_id=record.id,
            reviewer_id=request.finalized_by,
            reviewed_at=datetime.utcnow(),
            review_action="finalized",
            review_notes=request.final_notes,
            changes_made={"finalized": True}
        )
        self.db.add(review_log)

        record.final_transcript = final_transcript
        record.finalized_by = request.finalized_by
        record.finalized_at = datetime.utcnow()
        record.status = "finalized"

        if record.extra_data is None:
            record.extra_data = {}
        record.extra_data["finalization_notes"] = request.final_notes

        await self.db.commit()
        await self.db.refresh(record)

        return record

    async def update_record(
        self,
        record_id: int,
        request: CourtRecordUpdate
    ) -> CourtRecord:
        record = await self.get_record(record_id)
        if not record:
            raise ValueError(f"庭审记录 {record_id} 不存在")

        update_data = request.model_dump(exclude_unset=True)
        for field, value in update_data.items():
            setattr(record, field, value)

        record.updated_at = datetime.utcnow()

        await self.db.commit()
        await self.db.refresh(record)

        return record
