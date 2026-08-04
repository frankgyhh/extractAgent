"""Source-aware chunking for native text, tables, and OCR lines."""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass

from chemextract.schemas import DocumentBlock, DocumentChunk, SourceType

CHUNK_SCHEMA_VERSION = 2


def chunks_use_current_schema(chunks: list[DocumentChunk]) -> bool:
    """Return whether a persisted snapshot uses the current chunk contract."""

    return bool(chunks) and all(
        chunk.metadata.get("chunk_schema_version") == CHUNK_SCHEMA_VERSION for chunk in chunks
    )


def compute_index_version(chunks: list[DocumentChunk]) -> str:
    """Hash the complete normalized chunk snapshot for cache and index coherence."""

    payload = "\n".join(
        chunk.model_dump_json() for chunk in sorted(chunks, key=lambda item: item.chunk_id)
    )
    return f"sha256:{hashlib.sha256(payload.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True, slots=True)
class ChunkingConfig:
    """Deterministic limits used before building Dense and BM25 indexes."""

    text_max_characters: int = 1_200
    text_overlap_characters: int = 150
    ocr_max_characters: int = 800
    ocr_overlap_lines: int = 1
    # One data row is one candidate experimental record. Repeating the header keeps
    # every row independently retrievable without mixing conditions across runs.
    table_rows_per_chunk: int = 1

    def __post_init__(self) -> None:
        if self.text_max_characters < 200:
            raise ValueError("text_max_characters must be at least 200")
        if not 0 <= self.text_overlap_characters < self.text_max_characters:
            raise ValueError("text overlap must be non-negative and smaller than the chunk")
        if self.ocr_max_characters < 100:
            raise ValueError("ocr_max_characters must be at least 100")
        if self.ocr_overlap_lines < 0:
            raise ValueError("ocr_overlap_lines cannot be negative")
        if self.table_rows_per_chunk < 1:
            raise ValueError("table_rows_per_chunk must be positive")


def _stable_chunk_id(
    *,
    paper_id: str,
    source_type: SourceType,
    pages: list[int],
    block_ids: list[str],
    content: str,
) -> str:
    payload = "|".join(
        [
            paper_id,
            source_type.value,
            ",".join(str(page) for page in pages),
            ",".join(block_ids),
            content,
        ]
    )
    digest = hashlib.sha1(payload.encode("utf-8")).hexdigest()[:16]
    return f"{paper_id}:chunk:{digest}"


def _split_with_overlap(text: str, maximum: int, overlap: int) -> list[str]:
    """Split near whitespace while retaining a deterministic character overlap."""

    normalized = "\n".join(line.rstrip() for line in text.splitlines()).strip()
    if not normalized:
        return []
    if len(normalized) <= maximum:
        return [normalized]

    chunks: list[str] = []
    start = 0
    length = len(normalized)
    while start < length:
        end = min(start + maximum, length)
        if end < length:
            minimum_break = start + maximum // 2
            newline_break = normalized.rfind("\n", minimum_break, end)
            space_break = normalized.rfind(" ", minimum_break, end)
            boundary = max(newline_break, space_break)
            if boundary > start:
                end = boundary
        content = normalized[start:end].strip()
        if content:
            chunks.append(content)
        if end >= length:
            break

        next_start = max(end - overlap, start + 1)
        while next_start < end and not normalized[next_start - 1].isspace():
            next_start += 1
        start = next_start if next_start < end else end
    return chunks


def _reading_order(block: DocumentBlock) -> tuple[float, float, int, str]:
    top = block.bbox.top if block.bbox is not None else float("inf")
    x0 = block.bbox.x0 if block.bbox is not None else float("inf")
    row = block.row_index if block.row_index is not None else 0
    return top, x0, row, block.block_id


def _chunk_sequence(chunk: DocumentChunk) -> int:
    value = chunk.metadata.get("sequence")
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _is_probable_table_data_row(block: DocumentBlock) -> bool:
    first_cell = block.text.split("|", maxsplit=1)[0].strip().casefold()
    if not first_cell or first_cell.startswith(("table", "catalyst")):
        return False
    numeric_tokens = re.findall(r"(?<![A-Za-z])\d+(?:\.\d+)?", block.text)
    return len(numeric_tokens) >= 2


class DocumentChunker:
    """Convert parser blocks into self-contained chunks for retrieval."""

    def __init__(self, config: ChunkingConfig | None = None) -> None:
        self._config = config or ChunkingConfig()

    def chunk(self, blocks: list[DocumentBlock]) -> list[DocumentChunk]:
        """Chunk multiple papers without allowing their content to mix."""

        text_blocks: list[DocumentBlock] = []
        ocr_blocks: list[DocumentBlock] = []
        table_blocks: list[DocumentBlock] = []
        for block in blocks:
            if block.source_type == SourceType.TABLE:
                table_blocks.append(block)
            elif block.source_type == SourceType.OCR_TEXT:
                ocr_blocks.append(block)
            else:
                text_blocks.append(block)

        chunks = [
            *self._chunk_text(text_blocks),
            *self._chunk_tables(table_blocks),
            *self._chunk_ocr(ocr_blocks),
        ]
        source_order = {
            SourceType.TEXT: 0,
            SourceType.TABLE_LIKE_TEXT: 1,
            SourceType.TABLE: 2,
            SourceType.OCR_TEXT: 3,
        }
        return sorted(
            chunks,
            key=lambda chunk: (
                chunk.paper_id,
                min(chunk.pages),
                source_order[chunk.source_type],
                chunk.table_id or chunk.block_ids[0],
                _chunk_sequence(chunk),
                chunk.chunk_id,
            ),
        )

    def _chunk_text(self, blocks: list[DocumentBlock]) -> list[DocumentChunk]:
        chunks: list[DocumentChunk] = []
        for block in sorted(blocks, key=lambda item: (item.paper_id, item.page, item.block_id)):
            segments = _split_with_overlap(
                block.text,
                self._config.text_max_characters,
                self._config.text_overlap_characters,
            )
            for sequence, content in enumerate(segments):
                pages = [block.page]
                block_ids = [block.block_id]
                chunks.append(
                    DocumentChunk(
                        chunk_id=_stable_chunk_id(
                            paper_id=block.paper_id,
                            source_type=block.source_type,
                            pages=pages,
                            block_ids=block_ids,
                            content=content,
                        ),
                        paper_id=block.paper_id,
                        pages=pages,
                        source_type=block.source_type,
                        content=content,
                        section=block.section,
                        block_ids=block_ids,
                        metadata={
                            "chunk_schema_version": CHUNK_SCHEMA_VERSION,
                            "parser": block.parser,
                            "sequence": sequence,
                            "overlap_characters": self._config.text_overlap_characters,
                        },
                    )
                )
        return chunks

    def _chunk_tables(self, blocks: list[DocumentBlock]) -> list[DocumentChunk]:
        groups: dict[tuple[str, str], list[DocumentBlock]] = defaultdict(list)
        for block in blocks:
            table_key = block.table_id or block.block_id
            groups[(block.paper_id, table_key)].append(block)

        chunks: list[DocumentChunk] = []
        for (paper_id, table_id), table_blocks in sorted(groups.items()):
            ordered = sorted(table_blocks, key=_reading_order)
            first_data_index = next(
                (
                    index
                    for index, block in enumerate(ordered)
                    if _is_probable_table_data_row(block)
                ),
                1,
            )
            header_blocks = ordered[:first_data_index]
            data_rows = ordered[first_data_index:]
            parser = header_blocks[0].parser if header_blocks else ordered[0].parser
            row_groups = [
                data_rows[index : index + self._config.table_rows_per_chunk]
                for index in range(0, len(data_rows), self._config.table_rows_per_chunk)
            ] or [[]]

            for sequence, rows in enumerate(row_groups):
                selected = [*header_blocks, *rows]
                pages = sorted({block.page for block in selected})
                block_ids = [block.block_id for block in selected]
                header_text = "\n".join(f"- {block.text}" for block in header_blocks)
                row_text = "\n".join(f"- {block.text}" for block in rows)
                content = f"Table context:\n{header_text}"
                if row_text:
                    content = f"{content}\nTable rows:\n{row_text}"
                row_indexes = [block.row_index for block in rows if block.row_index is not None]
                chunks.append(
                    DocumentChunk(
                        chunk_id=_stable_chunk_id(
                            paper_id=paper_id,
                            source_type=SourceType.TABLE,
                            pages=pages,
                            block_ids=block_ids,
                            content=content,
                        ),
                        paper_id=paper_id,
                        pages=pages,
                        source_type=SourceType.TABLE,
                        content=content,
                        table_id=table_id,
                        block_ids=block_ids,
                        metadata={
                            "chunk_schema_version": CHUNK_SCHEMA_VERSION,
                            "parser": parser,
                            "sequence": sequence,
                            "row_start": min(row_indexes) if row_indexes else None,
                            "row_end": max(row_indexes) if row_indexes else None,
                            "header_block_ids": ",".join(block.block_id for block in header_blocks),
                        },
                    )
                )
        return chunks

    def _chunk_ocr(self, blocks: list[DocumentBlock]) -> list[DocumentChunk]:
        groups: dict[tuple[str, int], list[DocumentBlock]] = defaultdict(list)
        for block in blocks:
            groups[(block.paper_id, block.page)].append(block)

        chunks: list[DocumentChunk] = []
        for (paper_id, page), page_blocks in sorted(groups.items()):
            ordered = sorted(page_blocks, key=_reading_order)
            start = 0
            sequence = 0
            while start < len(ordered):
                selected: list[DocumentBlock] = []
                content_length = 0
                cursor = start
                while cursor < len(ordered):
                    candidate = ordered[cursor]
                    additional = len(candidate.text) + (1 if selected else 0)
                    if selected and content_length + additional > self._config.ocr_max_characters:
                        break
                    selected.append(candidate)
                    content_length += additional
                    cursor += 1

                content = "\n".join(block.text for block in selected)
                block_ids = [block.block_id for block in selected]
                confidences = [
                    block.ocr_confidence for block in selected if block.ocr_confidence is not None
                ]
                chunks.append(
                    DocumentChunk(
                        chunk_id=_stable_chunk_id(
                            paper_id=paper_id,
                            source_type=SourceType.OCR_TEXT,
                            pages=[page],
                            block_ids=block_ids,
                            content=content,
                        ),
                        paper_id=paper_id,
                        pages=[page],
                        source_type=SourceType.OCR_TEXT,
                        content=content,
                        block_ids=block_ids,
                        metadata={
                            "chunk_schema_version": CHUNK_SCHEMA_VERSION,
                            "parser": selected[0].parser,
                            "sequence": sequence,
                            "mean_ocr_confidence": (
                                sum(confidences) / len(confidences) if confidences else None
                            ),
                        },
                    )
                )
                if cursor >= len(ordered):
                    break
                start = max(cursor - self._config.ocr_overlap_lines, start + 1)
                sequence += 1
        return chunks
