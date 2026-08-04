# ruff: noqa: RUF001
"""Versioned FastAPI routes; expensive work is deliberately absent."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from typing import Annotated, cast

from fastapi import (
    APIRouter,
    File,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse

from chemextract.api.contracts import ApiServices
from chemextract.api.schemas import (
    AgentMessageRequest,
    AgentMessageResponse,
    ConversationSessionListResponse,
    ConversationSessionResponse,
    CreateTaskRequest,
    HealthResponse,
    PaperResponse,
    TaskAcceptedResponse,
    TaskResultsResponse,
    TaskStatusResponse,
)
from chemextract.api.uploads import store_pdf_upload
from chemextract.conversation import (
    DEFAULT_CONVERSATION_TITLE,
    DEFAULT_EXTRACTION_FIELDS,
    ConversationAnalysis,
    ConversationIntent,
    ConversationRole,
    ConversationStage,
    ConversationState,
    ConversationTurn,
    ExtractionRequestDraft,
    build_capability_reply,
    build_evidence_reply,
    fallback_analysis,
)
from chemextract.core.errors import AgentExecutionError, ConfigurationError
from chemextract.exporters import ExportFormat, export_paths
from chemextract.runtime import TaskProgress
from chemextract.schemas import FIELD_REGISTRY, ExtractionTask, FieldName, TaskStatus

router = APIRouter()

_TERMINAL_STATUSES = {
    TaskStatus.COMPLETED,
    TaskStatus.COMPLETED_WITH_REVIEW,
    TaskStatus.NEEDS_CLARIFICATION,
    TaskStatus.UNSUPPORTED,
    TaskStatus.FAILED,
}
_STATUS_PERCENT = {
    TaskStatus.QUEUED: 0,
    TaskStatus.PARSING: 10,
    TaskStatus.INDEXING: 35,
    TaskStatus.EXTRACTING: 45,
    TaskStatus.VALIDATING: 85,
}


def _services(request: Request) -> ApiServices:
    return cast(ApiServices, request.app.state.services)


@router.get("/health/live", response_model=HealthResponse, tags=["health"])
async def liveness() -> HealthResponse:
    return HealthResponse(status="ok")


@router.get("/health/ready", response_model=HealthResponse, tags=["health"])
async def readiness(request: Request, response: Response) -> HealthResponse:
    services = _services(request)
    outcomes = await asyncio.gather(
        services.repository.ping(),
        services.runtime.ping(),
        return_exceptions=True,
    )
    dependencies = {
        "mysql": "ok" if not isinstance(outcomes[0], BaseException) else "unavailable",
        "redis": "ok" if not isinstance(outcomes[1], BaseException) else "unavailable",
    }
    ready = all(value == "ok" for value in dependencies.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return HealthResponse(status="ok" if ready else "degraded", dependencies=dependencies)


@router.post(
    "/api/v1/papers",
    response_model=PaperResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["papers"],
)
async def upload_paper(
    request: Request,
    file: Annotated[UploadFile, File(description="Chemical literature PDF")],
    response: Response,
) -> PaperResponse:
    services = _services(request)
    stored = await store_pdf_upload(
        file,
        paths=services.paths,
        max_bytes=services.settings.api_max_upload_bytes,
    )
    existing = await services.repository.get_paper_upload(stored.upload.paper_id)
    if existing is not None and existing.file_sha256 == stored.upload.file_sha256:
        response.status_code = status.HTTP_200_OK
        return PaperResponse(
            paper_id=existing.paper_id,
            file_name=existing.file_name,
            status="uploaded",
            deduplicated=True,
        )
    created = await services.repository.register_paper_upload(stored.upload)
    deduplicated = not created
    if deduplicated:
        response.status_code = status.HTTP_200_OK
    return PaperResponse(
        paper_id=stored.upload.paper_id,
        file_name=stored.upload.file_name,
        status="uploaded",
        deduplicated=deduplicated,
    )


@router.get("/api/v1/papers/{paper_id}", response_model=PaperResponse, tags=["papers"])
async def get_paper(paper_id: str, request: Request) -> PaperResponse:
    services = _services(request)
    upload = await services.repository.get_paper_upload(paper_id)
    if upload is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    persisted = await services.repository.get_persisted_document(paper_id)
    if persisted is None:
        return PaperResponse(
            paper_id=upload.paper_id,
            file_name=upload.file_name,
            status="uploaded",
        )
    return PaperResponse(
        paper_id=upload.paper_id,
        file_name=upload.file_name,
        status=persisted.manifest.parse_status,
        page_count=persisted.manifest.page_count,
        index_version=persisted.manifest.index_version,
        warnings=persisted.manifest.warnings,
    )


@router.post(
    "/api/v1/tasks",
    response_model=TaskAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
    tags=["tasks"],
)
async def create_task(
    payload: CreateTaskRequest,
    request: Request,
    idempotency_key: Annotated[
        str,
        Header(alias="Idempotency-Key", min_length=8, max_length=128),
    ],
) -> TaskAcceptedResponse:
    services = _services(request)
    return await _accept_task(services, payload, idempotency_key)


@router.post(
    "/api/v1/agent/messages",
    response_model=AgentMessageResponse,
    tags=["agent"],
)
async def send_agent_message(
    payload: AgentMessageRequest,
    request: Request,
) -> AgentMessageResponse:
    services = _services(request)
    state = await _load_conversation_state(services, payload.session_id)
    assert state is not None
    current_task = None
    task_id = payload.task_id or state.active_task_id
    if task_id is not None:
        current_task = await services.repository.get_task(task_id)
        if current_task is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    paper_id = (
        payload.paper_id
        or (current_task.paper_id if current_task is not None else None)
        or state.active_paper_id
    )
    if paper_id is not None and await services.repository.get_paper_upload(paper_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    if current_task is not None and paper_id != current_task.paper_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Task and paper context differ")

    state = state.model_copy(
        update={
            "title": (
                _conversation_title(payload.message)
                if state.title == DEFAULT_CONVERSATION_TITLE
                else state.title
            ),
            "active_paper_id": paper_id,
            "active_task_id": current_task.task_id if current_task is not None else None,
        }
    )
    if current_task is not None:
        state = await _reconcile_conversation_task_state(services, state, current_task)
    analysis = await _analyze_conversation(services, payload.message, state)
    user_turn = ConversationTurn(
        message_id=payload.message_id,
        session_id=payload.session_id,
        role=ConversationRole.USER,
        content=payload.message,
        intent=analysis.intent,
    )
    state = state.with_turn(user_turn)
    await _persist_conversation_state(services, state)
    await services.repository.append_conversation_message(user_turn)

    if analysis.intent == ConversationIntent.RESUME:
        if (
            current_task is None
            or state.stage != ConversationStage.RETRYABLE_FAILED
            or current_task.status != TaskStatus.FAILED
        ):
            return await _finish_conversation_turn(
                services,
                payload,
                state,
                ConversationIntent.CLARIFICATION,
                "resume_guard",
                "当前任务不处于可恢复的失败状态，无需执行重试。",
                suggestions=["查询当前任务进度"],
            )
        retried_task = await services.repository.prepare_task_retry(current_task.task_id)
        await services.runtime.delete_checkpoint(retried_task.task_id)
        await services.runtime.save_progress(
            TaskProgress(
                task_id=retried_task.task_id,
                status=TaskStatus.QUEUED,
                stage="retry_queued",
                percent=0,
                message=f"Retry attempt {retried_task.attempt_count} queued",
            )
        )
        queue_message_id = await services.runtime.reenqueue(retried_task)
        accepted = TaskAcceptedResponse(
            task_id=retried_task.task_id,
            paper_id=retried_task.paper_id,
            status=retried_task.status,
            attempt_count=retried_task.attempt_count,
            queue_message_id=queue_message_id,
            deduplicated=False,
        )
        state = state.model_copy(update={"stage": ConversationStage.RUNNING})
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "task_resume",
            (
                "已恢复上次确认的抽取任务，将复用原 PDF、字段和筛选条件，"
                "从安全的文档处理节点重新执行。"
            ),
            task=accepted,
            suggestions=["当前任务进行到哪里了？"],
        )

    if analysis.intent == ConversationIntent.CAPABILITIES:
        attachment_note = (
            "\n\n当前 PDF 已绑定到会话，但我还没有启动抽取任务。" if paper_id is not None else ""
        )
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "capability_guide",
            build_capability_reply() + attachment_note,
            suggestions=[
                "按默认字段生成抽取计划",
                "只抽取催化剂、温度、转化率和选择性",
            ],
        )

    if analysis.intent == ConversationIntent.CANCELLATION:
        state = state.model_copy(update={"draft": None, "stage": ConversationStage.IDLE})
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "plan_cancellation",
            "已取消当前抽取计划，PDF 仍保留在本次会话中。",
            suggestions=["重新生成默认抽取计划", "我能抽取哪些字段？"],
        )

    if analysis.intent == ConversationIntent.CONFIRMATION:
        if state.draft is None or paper_id is None:
            return await _finish_conversation_turn(
                services,
                payload,
                state,
                ConversationIntent.CLARIFICATION,
                "confirmation_guard",
                "当前没有等待确认的抽取计划。请先附加 PDF 并说明抽取要求。",
                suggestions=["选择 PDF", "按默认字段生成抽取计划"],
            )
        accepted = await _accept_task(
            services,
            CreateTaskRequest(
                paper_id=paper_id,
                instruction=state.draft.instruction,
                requested_fields=state.draft.requested_fields,
                filters=state.draft.filters,
            ),
            payload.message_id,
        )
        state = state.model_copy(
            update={
                "last_confirmed_plan": state.draft,
                "draft": None,
                "stage": ConversationStage.RUNNING,
                "active_task_id": accepted.task_id,
            }
        )
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "plan_confirmation",
            "抽取计划已确认并保存为任务 Checkpoint，Worker 将开始 PDF/OCR、RAG 和 ReAct 抽取。",
            task=accepted,
            suggestions=["当前任务进行到哪了？"],
        )

    if analysis.intent == ConversationIntent.EXTRACTION:
        if paper_id is None:
            return await _finish_conversation_turn(
                services,
                payload,
                state,
                ConversationIntent.CLARIFICATION,
                "attachment_guard",
                "请先在消息中附加一篇 PDF，再告诉我需要抽取的字段和筛选条件。",
                suggestions=["选择 PDF", "我能抽取哪些字段？"],
            )
        if analysis.needs_clarification:
            return await _finish_conversation_turn(
                services,
                payload,
                state,
                ConversationIntent.CLARIFICATION,
                "semantic_clarification",
                analysis.clarification_question or "请进一步说明需要抽取的化学字段。",
            )
        requested_fields, uses_default = _resolve_draft_fields(analysis, state, payload.message)
        draft = ExtractionRequestDraft(
            instruction=payload.message,
            requested_fields=requested_fields,
            filters=analysis.filters,
            uses_default_fields=uses_default,
        )
        state = state.model_copy(
            update={"draft": draft, "stage": ConversationStage.AWAITING_CONFIRMATION}
        )
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "extraction_plan",
            _build_plan_reply(draft),
            suggestions=["确认并开始抽取", "取消当前计划"],
        )

    if paper_id is None:
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            ConversationIntent.CLARIFICATION,
            "attachment_guard",
            "请先在消息中附加一篇 PDF，再告诉我需要抽取的字段和筛选条件。",
            suggestions=["选择 PDF", "我能抽取哪些字段？"],
        )

    if analysis.intent == ConversationIntent.EXPORT:
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "result_export",
            (
                "结果区已经提供 JSON 和 Excel 两种导出格式。"
                "导出内容包含字段值、页码、原文证据和复核状态。"
            ),
            suggestions=["转化率的证据在哪一页？", "重新抽取缺失字段"],
        )
    if analysis.intent == ConversationIntent.STATUS and current_task is not None:
        progress = await services.runtime.get_progress(current_task.task_id)
        status_value = progress.status if progress is not None else current_task.status
        percent = (
            progress.percent
            if progress is not None
            else (100 if current_task.status in _TERMINAL_STATUSES else 0)
        )
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "task_status",
            f"当前任务状态为 {status_value.value}，进度 {percent}%。",
            suggestions=["任务完成后追问字段证据", "导出 Excel"],
        )
    if analysis.intent == ConversationIntent.EVIDENCE:
        if current_task is None:
            return await _finish_conversation_turn(
                services,
                payload,
                state,
                ConversationIntent.CLARIFICATION,
                "task_context_guard",
                "请先完成一次抽取任务，我才能基于已保存的证据回答追问。",
            )
        records = await services.repository.get_experiment_records(current_task.task_id)
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "evidence_trace",
            build_evidence_reply(records, payload.message),
            suggestions=["导出 Excel", "催化剂的证据在哪一页？"],
        )
    if analysis.intent == ConversationIntent.CLARIFICATION:
        return await _finish_conversation_turn(
            services,
            payload,
            state,
            analysis.intent,
            "followup_guide",
            "我可以继续查询任务进度、追溯某个字段的原文证据、重新抽取，或者导出结果。请明确告诉我下一步要求。",
            suggestions=["当前任务进行到哪了？", "转化率的证据在哪一页？", "导出 Excel"],
        )

    return await _finish_conversation_turn(
        services,
        payload,
        state,
        ConversationIntent.CLARIFICATION,
        "followup_guide",
        "我没有确认要执行的操作。你可以询问能力、生成抽取计划、查询状态或追溯证据。",
    )


@router.get(
    "/api/v1/agent/sessions",
    response_model=ConversationSessionListResponse,
    tags=["agent"],
)
async def list_agent_sessions(
    request: Request,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ConversationSessionListResponse:
    services = _services(request)
    sessions = await services.repository.list_conversation_sessions(limit=limit)
    return ConversationSessionListResponse(sessions=sessions)


@router.get(
    "/api/v1/agent/sessions/{session_id}",
    response_model=ConversationSessionResponse,
    tags=["agent"],
)
async def get_agent_session(session_id: str, request: Request) -> ConversationSessionResponse:
    services = _services(request)
    state = await _load_conversation_state(services, session_id, create=False)
    if state is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    if state.active_task_id is not None:
        active_task = await services.repository.get_task(state.active_task_id)
        if active_task is not None:
            state = await _reconcile_conversation_task_state(services, state, active_task)
    messages = await services.repository.list_conversation_messages(session_id)
    return ConversationSessionResponse(
        session_id=session_id,
        title=state.title,
        stage=state.stage,
        active_paper_id=state.active_paper_id,
        active_task_id=state.active_task_id,
        plan=state.draft or state.last_confirmed_plan,
        messages=messages,
    )


async def _accept_task(
    services: ApiServices,
    payload: CreateTaskRequest,
    idempotency_key: str,
) -> TaskAcceptedResponse:
    if await services.repository.get_paper_upload(payload.paper_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Paper not found")
    task_id = _task_id(payload.paper_id, idempotency_key)
    task = ExtractionTask(
        task_id=task_id,
        paper_id=payload.paper_id,
        instruction=payload.instruction,
        requested_fields=payload.requested_fields,
        filters=payload.filters,
    )
    created = await services.repository.create_task(task)
    message_id = await services.runtime.enqueue(task)
    return TaskAcceptedResponse(
        task_id=task_id,
        paper_id=task.paper_id,
        status=task.status,
        attempt_count=task.attempt_count,
        queue_message_id=message_id,
        deduplicated=not created,
    )


async def _load_conversation_state(
    services: ApiServices,
    session_id: str,
    *,
    create: bool = True,
) -> ConversationState | None:
    state = await services.runtime.get_conversation_state(session_id)
    if state is not None:
        if state.title == DEFAULT_CONVERSATION_TITLE:
            durable_state = await services.repository.get_conversation_state(session_id)
            if durable_state is not None and durable_state.title != state.title:
                state = state.model_copy(update={"title": durable_state.title})
                await services.runtime.save_conversation_state(state)
        return state
    state = await services.repository.get_conversation_state(session_id)
    if state is not None:
        await services.runtime.save_conversation_state(state)
        return state
    return ConversationState(session_id=session_id) if create else None


async def _persist_conversation_state(services: ApiServices, state: ConversationState) -> None:
    await services.repository.save_conversation_state(state)
    await services.runtime.save_conversation_state(state)


async def _reconcile_conversation_task_state(
    services: ApiServices,
    state: ConversationState,
    task: ExtractionTask,
) -> ConversationState:
    """Project durable task terminal state into resumable conversation memory."""

    stage_by_status = {
        TaskStatus.COMPLETED: ConversationStage.COMPLETED,
        TaskStatus.COMPLETED_WITH_REVIEW: ConversationStage.NEEDS_REVIEW,
        TaskStatus.NEEDS_CLARIFICATION: ConversationStage.NEEDS_REVIEW,
        TaskStatus.UNSUPPORTED: ConversationStage.NEEDS_REVIEW,
        TaskStatus.FAILED: ConversationStage.RETRYABLE_FAILED,
    }
    target_stage = stage_by_status.get(task.status)
    if target_stage is None:
        return state
    confirmed_plan = state.last_confirmed_plan or ExtractionRequestDraft(
        instruction=task.instruction,
        requested_fields=task.requested_fields or list(DEFAULT_EXTRACTION_FIELDS),
        filters=task.filters,
        uses_default_fields=not task.requested_fields,
    )
    reconciled = state.model_copy(
        update={
            "stage": target_stage,
            "active_paper_id": task.paper_id,
            "active_task_id": task.task_id,
            "last_confirmed_plan": confirmed_plan,
        }
    )
    if reconciled != state:
        await _persist_conversation_state(services, reconciled)
    return reconciled


async def _analyze_conversation(
    services: ApiServices,
    message: str,
    state: ConversationState,
) -> ConversationAnalysis:
    safe_fallback = fallback_analysis(message=message, state=state)
    explicit_capability_question = safe_fallback.intent == ConversationIntent.CAPABILITIES and any(
        term in message.casefold() for term in ("字段", "参数", "能做什么", "支持什么")
    )
    deterministic_control_intents = {
        ConversationIntent.RESUME,
        ConversationIntent.CONFIRMATION,
        ConversationIntent.CANCELLATION,
    }
    if (
        safe_fallback.intent in deterministic_control_intents
        or explicit_capability_question
        or services.conversation_interpreter is None
    ):
        return safe_fallback
    try:
        return await asyncio.to_thread(
            services.conversation_interpreter.analyze,
            message=message,
            state=state,
        )
    except (AgentExecutionError, ConfigurationError):
        return safe_fallback


def _resolve_draft_fields(
    analysis: ConversationAnalysis,
    state: ConversationState,
    message: str,
) -> tuple[list[FieldName], bool]:
    requested = list(dict.fromkeys(analysis.requested_fields))
    previous = state.draft
    normalized = message.casefold()
    broad_default_request = any(
        term in normalized
        for term in (
            "默认字段",
            "默认参数",
            "全部字段",
            "所有字段",
            "全部参数",
            "所有参数",
            "相关反应参数",
            "完整实验记录",
        )
    )
    explicit_previous_request = any(
        term in normalized for term in ("沿用", "之前", "刚才", "和上次一样", "继续这个计划")
    )
    if previous is not None and requested:
        if any(term in normalized for term in ("增加", "加上", "还要", "补充")):
            return list(dict.fromkeys([*previous.requested_fields, *requested])), False
        if any(term in normalized for term in ("删除", "去掉", "不需要", "不要")):
            remaining = [field for field in previous.requested_fields if field not in requested]
            return remaining or list(DEFAULT_EXTRACTION_FIELDS), not remaining
        return requested, False
    if requested:
        return requested, False
    if broad_default_request:
        return list(DEFAULT_EXTRACTION_FIELDS), True
    if previous is not None and explicit_previous_request:
        return previous.requested_fields, previous.uses_default_fields
    if previous is not None:
        # A new ambiguous request must not silently reuse a stale field list.
        return list(DEFAULT_EXTRACTION_FIELDS), True
    return list(DEFAULT_EXTRACTION_FIELDS), True


def _build_plan_reply(draft: ExtractionRequestDraft) -> str:
    labels = "、".join(FIELD_REGISTRY[field].label for field in draft.requested_fields)
    profile = "默认催化实验字段" if draft.uses_default_fields else "用户指定字段"
    filter_note = f"，包含 {len(draft.filters)} 个筛选条件" if draft.filters else "，没有筛选条件"
    return (
        f"我已生成待确认的抽取计划（{profile}{filter_note}）：\n{labels}\n\n"
        "当前尚未启动 PDF 解析和抽取。你可以确认执行，也可以继续增删字段或修改筛选条件。"
    )


def _conversation_title(message: str) -> str:
    normalized = " ".join(message.split())
    if not normalized:
        return DEFAULT_CONVERSATION_TITLE
    return normalized if len(normalized) <= 28 else f"{normalized[:28]}…"


async def _finish_conversation_turn(
    services: ApiServices,
    payload: AgentMessageRequest,
    state: ConversationState,
    intent: ConversationIntent,
    skill: str,
    reply: str,
    *,
    task: TaskAcceptedResponse | None = None,
    suggestions: list[str] | None = None,
) -> AgentMessageResponse:
    assistant_turn = ConversationTurn(
        message_id=f"reply-{payload.message_id}",
        session_id=payload.session_id,
        role=ConversationRole.ASSISTANT,
        content=reply,
        intent=intent,
        skill=skill,
    )
    state = state.with_turn(assistant_turn)
    await _persist_conversation_state(services, state)
    await services.repository.append_conversation_message(assistant_turn)
    return AgentMessageResponse(
        session_id=payload.session_id,
        message_id=assistant_turn.message_id,
        intent=intent,
        skill=skill,
        reply=reply,
        task=task,
        stage=state.stage,
        plan=state.draft or state.last_confirmed_plan,
        suggestions=suggestions or [],
    )


@router.get("/api/v1/tasks/{task_id}", response_model=TaskStatusResponse, tags=["tasks"])
async def get_task_status(task_id: str, request: Request) -> TaskStatusResponse:
    services = _services(request)
    task = await services.repository.get_task(task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    progress = await services.runtime.get_progress(task_id)
    if progress is not None:
        return TaskStatusResponse(
            task_id=task.task_id,
            paper_id=task.paper_id,
            status=progress.status,
            attempt_count=task.attempt_count,
            stage=progress.stage,
            percent=progress.percent,
            message=progress.message,
        )
    percent = 100 if task.status in _TERMINAL_STATUSES else _STATUS_PERCENT.get(task.status, 0)
    return TaskStatusResponse(
        task_id=task.task_id,
        paper_id=task.paper_id,
        status=task.status,
        attempt_count=task.attempt_count,
        stage=task.status.value,
        percent=percent,
    )


@router.get(
    "/api/v1/tasks/{task_id}/results",
    response_model=TaskResultsResponse,
    tags=["tasks"],
)
async def get_task_results(task_id: str, request: Request) -> TaskResultsResponse:
    services = _services(request)
    task = await services.repository.get_task(task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    if task.status not in _TERMINAL_STATUSES:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Task is still {task.status.value}")
    records = await services.repository.get_experiment_records(task_id)
    return TaskResultsResponse(
        task_id=task.task_id,
        paper_id=task.paper_id,
        status=task.status,
        records=records,
    )


@router.get(
    "/api/v1/tasks/{task_id}/exports/{export_format}",
    response_class=FileResponse,
    tags=["tasks"],
)
async def download_task_export(
    task_id: str,
    export_format: ExportFormat,
    request: Request,
) -> FileResponse:
    services = _services(request)
    task = await services.repository.get_task(task_id)
    if task is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    if task.status not in {TaskStatus.COMPLETED, TaskStatus.COMPLETED_WITH_REVIEW}:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Task status '{task.status.value}' has no downloadable result",
        )
    artifact = export_paths(services.paths, task_id).for_format(export_format)
    if not artifact.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Export artifact not found")
    media_type = (
        "application/json"
        if export_format == ExportFormat.JSON
        else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    return FileResponse(
        artifact,
        media_type=media_type,
        filename=f"chemextract-{task_id}-results.{export_format.value}",
        headers={"Cache-Control": "private, no-store"},
    )


def _task_id(paper_id: str, idempotency_key: str) -> str:
    fingerprint = sha256(f"{paper_id}\0{idempotency_key}".encode()).hexdigest()
    return f"task-{fingerprint[:32]}"
