# ruff: noqa: RUF001
"""Versioned FastAPI routes; expensive work is deliberately absent."""

from __future__ import annotations

import asyncio
from hashlib import sha256
from typing import Annotated, cast

from fastapi import APIRouter, File, Header, HTTPException, Request, Response, UploadFile, status
from fastapi.responses import FileResponse

from chemextract.api.contracts import ApiServices
from chemextract.api.schemas import (
    AgentMessageRequest,
    AgentMessageResponse,
    CreateTaskRequest,
    HealthResponse,
    PaperResponse,
    TaskAcceptedResponse,
    TaskResultsResponse,
    TaskStatusResponse,
)
from chemextract.api.uploads import store_pdf_upload
from chemextract.conversation import (
    ConversationIntent,
    build_capability_reply,
    build_evidence_reply,
    route_skill,
)
from chemextract.exporters import ExportFormat, export_paths
from chemextract.schemas import ExtractionTask, TaskStatus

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
    current_task = None
    if payload.task_id is not None:
        current_task = await services.repository.get_task(payload.task_id)
        if current_task is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Task not found")
    paper_id = payload.paper_id or (current_task.paper_id if current_task is not None else None)
    decision = route_skill(
        message=payload.message,
        has_paper=paper_id is not None,
        has_task=current_task is not None,
    )

    if decision.intent == ConversationIntent.CAPABILITIES:
        return _agent_response(
            payload,
            decision.intent,
            decision.skill,
            build_capability_reply(),
            suggestions=["附加 PDF 并抽取催化剂、温度和产率", "系统如何处理扫描型 PDF？"],
        )
    if paper_id is None:
        return _agent_response(
            payload,
            ConversationIntent.CLARIFICATION,
            "attachment_guard",
            "请先在消息中附加一篇 PDF，再告诉我需要抽取的字段和筛选条件。",
            suggestions=["选择 PDF", "我能抽取哪些字段？"],
        )
    if decision.intent == ConversationIntent.EXPORT:
        return _agent_response(
            payload,
            decision.intent,
            decision.skill,
            (
                "结果区已经提供 JSON 和 Excel 两种导出格式。"
                "导出内容包含字段值、页码、原文证据和复核状态。"
            ),
            suggestions=["转化率的证据在哪一页？", "重新抽取缺失字段"],
        )
    if decision.intent == ConversationIntent.STATUS and current_task is not None:
        progress = await services.runtime.get_progress(current_task.task_id)
        status_value = progress.status if progress is not None else current_task.status
        percent = (
            progress.percent
            if progress is not None
            else (100 if current_task.status in _TERMINAL_STATUSES else 0)
        )
        return _agent_response(
            payload,
            decision.intent,
            decision.skill,
            f"当前任务状态为 {status_value.value}，进度 {percent}%。",
            suggestions=["任务完成后追问字段证据", "导出 Excel"],
        )
    if decision.intent == ConversationIntent.EVIDENCE:
        if current_task is None:
            return _agent_response(
                payload,
                ConversationIntent.CLARIFICATION,
                "task_context_guard",
                "请先完成一次抽取任务，我才能基于已保存的证据回答追问。",
            )
        records = await services.repository.get_experiment_records(current_task.task_id)
        return _agent_response(
            payload,
            decision.intent,
            decision.skill,
            build_evidence_reply(records, payload.message),
            suggestions=["导出 Excel", "催化剂的证据在哪一页？"],
        )
    if decision.intent == ConversationIntent.CLARIFICATION:
        return _agent_response(
            payload,
            decision.intent,
            decision.skill,
            "我可以继续查询任务进度、追溯某个字段的原文证据、重新抽取，或者导出结果。请明确告诉我下一步要求。",
            suggestions=["当前任务进行到哪了？", "转化率的证据在哪一页？", "导出 Excel"],
        )

    accepted = await _accept_task(
        services,
        CreateTaskRequest(
            paper_id=paper_id,
            instruction=payload.message,
            requested_fields=[],
            filters=[],
        ),
        payload.message_id,
    )
    return _agent_response(
        payload,
        ConversationIntent.EXTRACTION,
        decision.skill,
        (
            "已理解你的抽取目标。我会先解析 PDF 并建立证据索引，"
            "再由 DeepSeek 生成字段计划并通过 MCP 工具完成抽取与校验。"
        ),
        task=accepted,
        suggestions=["任务完成后追问字段证据", "导出 Excel"],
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
        queue_message_id=message_id,
        deduplicated=not created,
    )


def _agent_response(
    payload: AgentMessageRequest,
    intent: ConversationIntent,
    skill: str,
    reply: str,
    *,
    task: TaskAcceptedResponse | None = None,
    suggestions: list[str] | None = None,
) -> AgentMessageResponse:
    return AgentMessageResponse(
        session_id=payload.session_id,
        message_id=f"reply-{payload.message_id}",
        intent=intent,
        skill=skill,
        reply=reply,
        task=task,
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
            stage=progress.stage,
            percent=progress.percent,
            message=progress.message,
        )
    percent = 100 if task.status in _TERMINAL_STATUSES else _STATUS_PERCENT.get(task.status, 0)
    return TaskStatusResponse(
        task_id=task.task_id,
        paper_id=task.paper_id,
        status=task.status,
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
