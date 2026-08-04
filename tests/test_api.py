# ruff: noqa: RUF001
"""HTTP contract tests with no MySQL, Redis, OCR, RAG, or LLM process."""

from __future__ import annotations

import shutil
import unittest
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient

from chemextract.api import ApiServices, create_app
from chemextract.conversation import (
    ConversationSessionSummary,
    ConversationState,
    ConversationTurn,
)
from chemextract.core import ProjectPaths, Settings
from chemextract.core.errors import PersistenceConflictError, RuntimeStateError
from chemextract.database import PaperUpload, PersistedDocument
from chemextract.exporters import export_paths
from chemextract.runtime import TaskProgress
from chemextract.schemas import ExperimentRecord, ExtractionTask, TaskStatus


class FakeRepository:
    def __init__(self) -> None:
        self.papers: dict[str, PaperUpload] = {}
        self.documents: dict[str, PersistedDocument] = {}
        self.tasks: dict[str, ExtractionTask] = {}
        self.records: dict[str, list[ExperimentRecord]] = {}
        self.conversations: dict[str, ConversationState] = {}
        self.messages: dict[str, list[ConversationTurn]] = {}
        self.available = True

    async def ping(self) -> None:
        if not self.available:
            raise ConnectionError("mysql unavailable")

    async def register_paper_upload(self, upload: PaperUpload) -> bool:
        if upload.paper_id in self.papers:
            return False
        self.papers[upload.paper_id] = upload
        return True

    async def get_paper_upload(self, paper_id: str) -> PaperUpload | None:
        return self.papers.get(paper_id)

    async def get_persisted_document(self, paper_id: str) -> PersistedDocument | None:
        return self.documents.get(paper_id)

    async def create_task(self, task: ExtractionTask) -> bool:
        existing = self.tasks.get(task.task_id)
        if existing is not None:
            if existing != task:
                raise PersistenceConflictError("conflicting task")
            return False
        self.tasks[task.task_id] = task
        return True

    async def get_task(self, task_id: str) -> ExtractionTask | None:
        return self.tasks.get(task_id)

    async def prepare_task_retry(self, task_id: str) -> ExtractionTask:
        task = self.tasks[task_id]
        if task.status != TaskStatus.FAILED:
            raise PersistenceConflictError("task is not failed")
        retried = task.model_copy(
            update={"status": TaskStatus.QUEUED, "attempt_count": task.attempt_count + 1}
        )
        self.tasks[task_id] = retried
        return retried

    async def get_experiment_records(self, task_id: str) -> list[ExperimentRecord]:
        return self.records.get(task_id, [])

    async def save_conversation_state(self, state: ConversationState) -> None:
        self.conversations[state.session_id] = state

    async def get_conversation_state(self, session_id: str) -> ConversationState | None:
        return self.conversations.get(session_id)

    async def append_conversation_message(self, turn: ConversationTurn) -> bool:
        turns = self.messages.setdefault(turn.session_id, [])
        if any(existing.message_id == turn.message_id for existing in turns):
            return False
        turns.append(turn)
        return True

    async def list_conversation_messages(self, session_id: str) -> list[ConversationTurn]:
        return list(self.messages.get(session_id, []))

    async def list_conversation_sessions(
        self,
        *,
        limit: int = 50,
    ) -> list[ConversationSessionSummary]:
        ordered = sorted(
            self.conversations.values(),
            key=lambda state: state.updated_at,
            reverse=True,
        )[:limit]
        return [
            ConversationSessionSummary(
                session_id=state.session_id,
                title=state.title,
                stage=state.stage,
                active_paper_id=state.active_paper_id,
                active_task_id=state.active_task_id,
                last_message=(
                    self.messages[state.session_id][-1].content
                    if self.messages.get(state.session_id)
                    else ""
                ),
                updated_at=state.updated_at,
            )
            for state in ordered
        ]


class FakeRuntime:
    def __init__(self) -> None:
        self.enqueued: list[ExtractionTask] = []
        self.progress: dict[str, TaskProgress] = {}
        self.conversations: dict[str, ConversationState] = {}
        self.reenqueued: list[ExtractionTask] = []
        self.deleted_checkpoints: list[str] = []
        self.available = True

    async def ping(self) -> None:
        if not self.available:
            raise ConnectionError("redis unavailable")

    async def enqueue(self, task: ExtractionTask) -> str:
        if not self.available:
            raise RuntimeStateError("redis unavailable")
        if all(existing.task_id != task.task_id for existing in self.enqueued):
            self.enqueued.append(task)
        return f"1-{len(self.enqueued)}"

    async def get_progress(self, task_id: str) -> TaskProgress | None:
        return self.progress.get(task_id)

    async def reenqueue(self, task: ExtractionTask) -> str:
        self.reenqueued.append(task)
        return f"retry-{len(self.reenqueued)}"

    async def save_progress(self, progress: TaskProgress) -> None:
        self.progress[progress.task_id] = progress

    async def delete_checkpoint(self, task_id: str) -> bool:
        self.deleted_checkpoints.append(task_id)
        return True

    async def save_conversation_state(self, state: ConversationState) -> None:
        self.conversations[state.session_id] = state

    async def get_conversation_state(self, session_id: str) -> ConversationState | None:
        return self.conversations.get(session_id)


class ApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.runtime_root = Path("data") / "test-api" / uuid4().hex
        self.paths = ProjectPaths.from_root(Path.cwd(), self.runtime_root)
        self.repository = FakeRepository()
        self.runtime = FakeRuntime()
        self.settings = Settings(
            _env_file=None,
            CHEMEXTRACT_DATA_DIR=str(self.runtime_root),
            API_MAX_UPLOAD_BYTES=1024,
        )
        services = ApiServices(
            repository=self.repository,
            runtime=self.runtime,
            paths=self.paths,
            settings=self.settings,
        )
        self.client_context = TestClient(create_app(services=services))
        self.client = self.client_context.__enter__()

    def tearDown(self) -> None:
        self.client_context.__exit__(None, None, None)
        if self.runtime_root.exists():
            shutil.rmtree(self.runtime_root)

    def upload_pdf(self, name: str = "paper.pdf") -> dict[str, object]:
        response = self.client.post(
            "/api/v1/papers",
            files={"file": (name, b"%PDF-1.7\n%%EOF", "application/pdf")},
        )
        self.assertEqual(response.status_code, 201)
        return response.json()

    def test_upload_is_content_addressed_and_deduplicated(self) -> None:
        first = self.upload_pdf("../unsafe/paper.pdf")
        second = self.client.post(
            "/api/v1/papers",
            files={"file": ("renamed.pdf", b"%PDF-1.7\n%%EOF", "application/pdf")},
        )

        self.assertEqual(first["file_name"], "paper.pdf")
        self.assertEqual(second.status_code, 200)
        self.assertTrue(second.json()["deduplicated"])
        paper_id = str(first["paper_id"])
        self.assertTrue((self.paths.uploads / f"{paper_id}.pdf").is_file())
        self.assertEqual(len(self.repository.papers), 1)

    def test_upload_rejects_non_pdf_and_oversized_content(self) -> None:
        wrong_extension = self.client.post(
            "/api/v1/papers",
            files={"file": ("paper.txt", b"%PDF-1.7", "application/pdf")},
        )
        wrong_magic = self.client.post(
            "/api/v1/papers",
            files={"file": ("paper.pdf", b"not a pdf", "application/pdf")},
        )
        oversized = self.client.post(
            "/api/v1/papers",
            files={"file": ("paper.pdf", b"%PDF-" + b"x" * 1020, "application/pdf")},
        )

        self.assertEqual(wrong_extension.status_code, 415)
        self.assertEqual(wrong_extension.json()["detail"]["code"], "unsupported_media_type")
        self.assertEqual(wrong_magic.status_code, 415)
        self.assertEqual(oversized.status_code, 413)
        self.assertIn("X-Request-ID", oversized.headers)
        self.assertEqual(list(self.paths.uploads.glob(".upload-*.tmp")), [])

    def test_upload_repairs_an_unregistered_partial_file(self) -> None:
        content = b"%PDF-1.7\n%%EOF"
        file_sha256 = sha256(content).hexdigest()
        paper_id = f"paper-{file_sha256}"
        self.paths.ensure_runtime_dirs()
        final_path = self.paths.uploads / f"{paper_id}.pdf"
        final_path.write_bytes(b"partial")

        response = self.client.post(
            "/api/v1/papers",
            files={"file": ("paper.pdf", content, "application/pdf")},
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(final_path.read_bytes(), content)
        self.assertIn(paper_id, self.repository.papers)

    def test_create_task_is_idempotent_and_only_enqueues(self) -> None:
        paper = self.upload_pdf()
        payload = {
            "paper_id": paper["paper_id"],
            "instruction": "Extract catalyst and reaction temperature with evidence.",
            "requested_fields": ["catalyst", "temperature"],
        }
        headers = {"Idempotency-Key": "browser-request-0001"}

        first = self.client.post("/api/v1/tasks", json=payload, headers=headers)
        second = self.client.post("/api/v1/tasks", json=payload, headers=headers)

        self.assertEqual(first.status_code, 202)
        self.assertEqual(first.json()["task_id"], second.json()["task_id"])
        self.assertFalse(first.json()["deduplicated"])
        self.assertTrue(second.json()["deduplicated"])
        self.assertEqual(len(self.repository.tasks), 1)
        self.assertEqual(len(self.runtime.enqueued), 1)

        conflict = self.client.post(
            "/api/v1/tasks",
            json={**payload, "instruction": "Extract pressure instead"},
            headers=headers,
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["detail"]["code"], "persistence_conflict")

    def test_agent_chat_explains_capabilities_and_requires_an_attachment(self) -> None:
        base = {
            "session_id": "session-browser-0001",
            "message_id": "message-browser-0001",
        }
        capabilities = self.client.post(
            "/api/v1/agent/messages",
            json={**base, "message": "你能抽取哪些字段？"},
        )
        clarification = self.client.post(
            "/api/v1/agent/messages",
            json={
                **base,
                "message_id": "message-browser-0002",
                "message": "请提取催化剂和反应温度",
            },
        )

        self.assertEqual(capabilities.status_code, 200)
        self.assertEqual(capabilities.json()["skill"], "capability_guide")
        self.assertIn("扫描型", capabilities.json()["reply"])
        self.assertEqual(clarification.json()["intent"], "clarification")
        self.assertIn("附加", clarification.json()["reply"])

    def test_capability_question_with_pdf_does_not_start_extraction(self) -> None:
        paper = self.upload_pdf()
        response = self.client.post(
            "/api/v1/agent/messages",
            json={
                "session_id": "session-capability-pdf",
                "message_id": "message-capability-pdf",
                "message": "我想抽取化学信息，我能抽取些什么参数呢？",
                "paper_id": paper["paper_id"],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["intent"], "capabilities")
        self.assertIn("还没有启动抽取任务", response.json()["reply"])
        self.assertEqual(self.repository.tasks, {})
        self.assertEqual(self.runtime.enqueued, [])

    def test_agent_chat_turn_creates_async_extraction_task(self) -> None:
        paper = self.upload_pdf()
        planned = self.client.post(
            "/api/v1/agent/messages",
            json={
                "session_id": "session-browser-0002",
                "message_id": "message-browser-0003",
                "message": "提取催化剂、温度和产率，并返回原文证据",
                "paper_id": paper["paper_id"],
            },
        )
        confirmed = self.client.post(
            "/api/v1/agent/messages",
            json={
                "session_id": "session-browser-0002",
                "message_id": "message-browser-0004",
                "message": "确认并开始抽取",
            },
        )

        self.assertEqual(planned.status_code, 200)
        self.assertEqual(planned.json()["stage"], "awaiting_confirmation")
        self.assertIsNone(planned.json()["task"])
        self.assertEqual(len(self.runtime.enqueued), 1)
        payload = confirmed.json()
        self.assertEqual(payload["intent"], "confirmation")
        self.assertEqual(payload["skill"], "plan_confirmation")
        self.assertEqual(payload["task"]["status"], "queued")
        task = self.repository.tasks[payload["task"]["task_id"]]
        self.assertEqual(task.instruction, "提取催化剂、温度和产率，并返回原文证据")
        self.assertEqual(
            [field.value for field in task.requested_fields],
            ["catalyst", "temperature", "yield"],
        )
        self.assertEqual(len(self.runtime.enqueued), 1)

        restored = self.client.get("/api/v1/agent/sessions/session-browser-0002")
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["active_task_id"], task.task_id)
        self.assertEqual(len(restored.json()["messages"]), 4)

    def test_agent_session_list_keeps_old_conversations_discoverable(self) -> None:
        messages = ("第一篇论文的催化剂抽取", "第二篇论文的产率抽取")
        for index, message in enumerate(messages, start=1):
            response = self.client.post(
                "/api/v1/agent/messages",
                json={
                    "session_id": f"session-history-{index:04d}",
                    "message_id": f"message-history-{index:04d}",
                    "message": message,
                },
            )
            self.assertEqual(response.status_code, 200)

        response = self.client.get("/api/v1/agent/sessions")

        self.assertEqual(response.status_code, 200)
        sessions = response.json()["sessions"]
        self.assertEqual(len(sessions), 2)
        self.assertEqual(
            {session["title"] for session in sessions},
            {
                "第一篇论文的催化剂抽取",
                "第二篇论文的产率抽取",
            },
        )
        self.assertTrue(all(session["last_message"] for session in sessions))

    def test_retry_recovers_after_redis_enqueue_failure(self) -> None:
        paper = self.upload_pdf()
        payload = {"paper_id": paper["paper_id"], "instruction": "Extract catalyst fields"}
        headers = {"Idempotency-Key": "browser-request-redis-retry"}
        self.runtime.available = False

        failed = self.client.post("/api/v1/tasks", json=payload, headers=headers)
        self.runtime.available = True
        recovered = self.client.post("/api/v1/tasks", json=payload, headers=headers)

        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.json()["detail"]["code"], "runtime_unavailable")
        self.assertEqual(recovered.status_code, 202)
        self.assertTrue(recovered.json()["deduplicated"])
        self.assertEqual(len(self.repository.tasks), 1)
        self.assertEqual(len(self.runtime.enqueued), 1)

    def test_failed_conversation_task_resumes_without_reupload_or_new_plan(self) -> None:
        paper = self.upload_pdf()
        session_id = "session-resume-failed"
        planned = self.client.post(
            "/api/v1/agent/messages",
            json={
                "session_id": session_id,
                "message_id": "message-resume-plan",
                "message": "提取催化剂、温度和产率，并返回原文证据",
                "paper_id": paper["paper_id"],
            },
        )
        self.assertEqual(planned.json()["stage"], "awaiting_confirmation")
        confirmed = self.client.post(
            "/api/v1/agent/messages",
            json={
                "session_id": session_id,
                "message_id": "message-resume-confirm",
                "message": "确认并开始抽取",
            },
        ).json()
        task_id = confirmed["task"]["task_id"]
        original = self.repository.tasks[task_id]
        self.repository.tasks[task_id] = original.model_copy(update={"status": TaskStatus.FAILED})
        self.runtime.progress[task_id] = TaskProgress(
            task_id=task_id,
            status=TaskStatus.FAILED,
            stage="failed",
            percent=100,
            message="table chunking failed",
        )

        restored = self.client.get(f"/api/v1/agent/sessions/{session_id}")
        resumed = self.client.post(
            "/api/v1/agent/messages",
            json={
                "session_id": session_id,
                "message_id": "message-resume-continue",
                "message": "继续",
            },
        )

        self.assertEqual(restored.json()["stage"], "retryable_failed")
        self.assertEqual(restored.json()["plan"]["instruction"], original.instruction)
        self.assertEqual(resumed.status_code, 200)
        payload = resumed.json()
        self.assertEqual(payload["intent"], "resume")
        self.assertEqual(payload["skill"], "task_resume")
        self.assertEqual(payload["stage"], "running")
        self.assertEqual(payload["task"]["task_id"], task_id)
        self.assertEqual(payload["task"]["attempt_count"], 1)
        self.assertEqual(self.repository.tasks[task_id].instruction, original.instruction)
        self.assertEqual(self.repository.tasks[task_id].requested_fields, original.requested_fields)
        self.assertEqual(self.runtime.deleted_checkpoints, [task_id])
        self.assertEqual([task.task_id for task in self.runtime.reenqueued], [task_id])

    def test_create_task_requires_known_paper_and_idempotency_key(self) -> None:
        payload = {"paper_id": "missing", "instruction": "Extract catalyst fields"}
        no_key = self.client.post("/api/v1/tasks", json=payload)
        unknown = self.client.post(
            "/api/v1/tasks",
            json=payload,
            headers={"Idempotency-Key": "browser-request-0002"},
        )

        self.assertEqual(no_key.status_code, 422)
        self.assertEqual(no_key.json()["detail"]["code"], "validation_error")
        self.assertEqual(unknown.status_code, 404)

    def test_status_prefers_redis_progress_and_results_require_terminal_task(self) -> None:
        paper = self.upload_pdf()
        accepted = self.client.post(
            "/api/v1/tasks",
            json={"paper_id": paper["paper_id"], "instruction": "Extract all known fields"},
            headers={"Idempotency-Key": "browser-request-0003"},
        ).json()
        task_id = str(accepted["task_id"])
        self.runtime.progress[task_id] = TaskProgress(
            task_id=task_id,
            status=TaskStatus.INDEXING,
            stage="rag_index_ready",
            percent=35,
        )

        progress = self.client.get(f"/api/v1/tasks/{task_id}")
        pending_results = self.client.get(f"/api/v1/tasks/{task_id}/results")
        task = self.repository.tasks[task_id]
        self.repository.tasks[task_id] = task.model_copy(update={"status": TaskStatus.COMPLETED})
        completed_results = self.client.get(f"/api/v1/tasks/{task_id}/results")

        artifacts = export_paths(self.paths, task_id)
        artifacts.directory.mkdir(parents=True, exist_ok=True)
        artifacts.json.write_text('{"record_count": 0}', encoding="utf-8")
        artifacts.xlsx.write_bytes(b"PK-test-workbook")
        json_export = self.client.get(f"/api/v1/tasks/{task_id}/exports/json")
        xlsx_export = self.client.get(f"/api/v1/tasks/{task_id}/exports/xlsx")

        self.assertEqual(progress.json()["stage"], "rag_index_ready")
        self.assertEqual(progress.json()["percent"], 35)
        self.assertEqual(pending_results.status_code, 409)
        self.assertEqual(completed_results.status_code, 200)
        self.assertEqual(completed_results.json()["records"], [])
        self.assertEqual(json_export.status_code, 200)
        self.assertEqual(json_export.headers["content-type"], "application/json")
        self.assertIn("attachment", json_export.headers["content-disposition"])
        self.assertEqual(xlsx_export.status_code, 200)
        self.assertTrue(xlsx_export.content.startswith(b"PK"))
        self.assertEqual(xlsx_export.headers["cache-control"], "private, no-store")

    def test_readiness_reports_dependency_failure(self) -> None:
        healthy = self.client.get("/health/ready")
        self.runtime.available = False
        degraded = self.client.get("/health/ready")

        self.assertEqual(healthy.status_code, 200)
        self.assertEqual(degraded.status_code, 503)
        self.assertEqual(degraded.json()["dependencies"]["redis"], "unavailable")


if __name__ == "__main__":
    unittest.main()
