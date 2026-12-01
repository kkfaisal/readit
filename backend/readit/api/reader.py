"""Reader API: selections (anchors) and question trees with streamed answers."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Literal, TypeVar

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from readit.api.deps import ProfileDep, RouterDep, SessionDep, SettingsDep
from readit.config import Settings
from readit.db.models import Anchor, Paper, Profile, QANode
from readit.llm.backends import StreamDelta, StreamDone
from readit.llm.router import LLMRouter
from readit.llm.types import CallContext, LLMError
from readit.services.reader import ask

router = APIRouter(tags=["reader"])

Rect = Annotated[
    list[Annotated[float, Field(ge=-0.05, le=1.05)]], Field(min_length=4, max_length=4)
]


class AnchorIn(BaseModel):
    kind: Literal["text", "area"]
    page: int = Field(ge=1, le=5000)
    rects: list[Rect] = Field(min_length=1, max_length=200)
    quote: str | None = Field(default=None, max_length=8000)
    image: str | None = Field(default=None, max_length=7_000_000)  # data URL for "area"


class AnchorOut(BaseModel):
    id: uuid.UUID
    kind: str
    page: int
    rects: list[list[float]]
    quote: str | None
    has_image: bool
    created_at: datetime


class NodeOut(BaseModel):
    id: uuid.UUID
    anchor_id: uuid.UUID
    parent_id: uuid.UUID | None
    relation: Literal["root", "followup", "branch"]
    question: str
    answer: str
    status: Literal["answering", "done", "error"]
    error: str | None
    pages: list[int]
    provider: str | None
    model: str | None
    created_at: datetime


class ThreadsOut(BaseModel):
    anchors: list[AnchorOut]
    nodes: list[NodeOut]


class AskIn(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    anchor_id: uuid.UUID | None = None  # for a new thread (relation "root")
    parent_id: uuid.UUID | None = None  # for "followup" and "branch"
    relation: Literal["root", "followup", "branch"] = "root"


def anchor_out(a: Anchor) -> AnchorOut:
    return AnchorOut(id=a.id, kind=a.kind, page=a.page, rects=a.rects, quote=a.quote,
                     has_image=bool(a.image_path), created_at=a.created_at)  # fmt: skip


def node_out(n: QANode) -> NodeOut:
    return NodeOut(
        id=n.id, anchor_id=n.anchor_id, parent_id=n.parent_id, relation=n.relation,
        question=n.question, answer=n.answer, status=n.status, error=n.error,
        pages=n.pages or [], provider=n.provider, model=n.model, created_at=n.created_at,
    )  # fmt: skip


async def _paper(session: AsyncSession, profile: Profile, paper_id: uuid.UUID) -> Paper:
    paper = await session.get(Paper, paper_id)
    if paper is None or paper.profile_id != profile.id:
        raise HTTPException(404, "Paper not found.")
    return paper


Owned = TypeVar("Owned", Anchor, QANode)


async def _owned[Owned: (Anchor, QANode)](
    session: AsyncSession, model: type[Owned], obj_id: uuid.UUID, profile: Profile
) -> Owned:
    obj = await session.get(model, obj_id)
    if obj is None or obj.profile_id != profile.id:
        raise HTTPException(404, "Not found.")
    return obj


# --------------------------------------------------------------------------- anchors & threads


@router.post("/papers/{paper_id}/anchors", response_model=AnchorOut)
async def create_anchor(
    paper_id: uuid.UUID, body: AnchorIn, profile: ProfileDep, session: SessionDep,
    settings: SettingsDep,
) -> AnchorOut:  # fmt: skip
    paper = await _paper(session, profile, paper_id)
    if paper.page_count and body.page > paper.page_count:
        raise HTTPException(422, "That page is not in this paper.")
    if body.kind == "text" and not (body.quote and body.quote.strip()):
        raise HTTPException(422, "Select some text first.")
    if body.kind == "area" and not body.image:
        raise HTTPException(422, "The selected area image is missing.")
    anchor = Anchor(profile_id=profile.id, paper_id=paper.id, kind=body.kind, page=body.page,
                    rects=body.rects, quote=(body.quote or "").strip()[:8000] or None)  # fmt: skip
    anchor.id = uuid.uuid4()
    if body.image:
        try:
            data = ask.decode_image(body.image)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        anchor.image_path = await asyncio.to_thread(
            ask.store_anchor_image, data, profile.id, anchor.id, settings
        )
    session.add(anchor)
    await session.commit()
    return anchor_out(anchor)


@router.get("/papers/{paper_id}/threads", response_model=ThreadsOut)
async def get_threads(paper_id: uuid.UUID, profile: ProfileDep, session: SessionDep) -> ThreadsOut:
    paper = await _paper(session, profile, paper_id)
    anchors = (
        await session.execute(
            select(Anchor).where(Anchor.paper_id == paper.id, Anchor.profile_id == profile.id)
            .order_by(Anchor.page, Anchor.created_at)
        )
    ).scalars()  # fmt: skip
    nodes = (
        await session.execute(
            select(QANode).where(QANode.paper_id == paper.id, QANode.profile_id == profile.id)
            .order_by(QANode.created_at)
        )
    ).scalars()  # fmt: skip
    return ThreadsOut(anchors=[anchor_out(a) for a in anchors], nodes=[node_out(n) for n in nodes])


@router.get("/anchors/{anchor_id}/image")
async def anchor_image(
    anchor_id: uuid.UUID, profile: ProfileDep, session: SessionDep
) -> FileResponse:
    anchor: Anchor = await _owned(session, Anchor, anchor_id, profile)
    if not anchor.image_path:
        raise HTTPException(404, "This selection has no image.")
    return FileResponse(anchor.image_path)


@router.delete("/anchors/{anchor_id}", status_code=204)
async def delete_anchor(anchor_id: uuid.UUID, profile: ProfileDep, session: SessionDep) -> None:
    """Delete a selection and every question asked about it."""
    anchor: Anchor = await _owned(session, Anchor, anchor_id, profile)
    path = anchor.image_path
    await session.delete(anchor)
    await session.commit()
    if path:
        from pathlib import Path

        await asyncio.to_thread(Path(path).unlink, missing_ok=True)


@router.delete("/qa/{node_id}", status_code=204)
async def delete_node(node_id: uuid.UUID, profile: ProfileDep, session: SessionDep) -> None:
    """Delete a question, its answer and everything asked below or beside it."""
    node: QANode = await _owned(session, QANode, node_id, profile)
    await session.delete(node)
    await session.commit()


# --------------------------------------------------------------------------- asking


def _sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


async def _answer_stream(
    node: QANode, paper: Paper, anchor: Anchor, parent: QANode | None, profile: Profile,
    session: AsyncSession, router: LLMRouter, settings: Settings,
) -> AsyncIterator[str]:  # fmt: skip
    yield _sse("node", node_out(node).model_dump(mode="json"))
    ctx = CallContext(profile_id=profile.id, paper_id=paper.id, local_only=paper.local_only)
    parts: list[str] = []
    try:
        context = await ask.build_context(
            session, router, profile, paper, anchor, parent, node.question, node.relation, ctx
        )
        async for event in router.stream(context.task, context.messages, ctx):
            if isinstance(event, StreamDelta):
                parts.append(event.text)
                yield _sse("delta", {"text": event.text})
            elif isinstance(event, StreamDone):
                node.answer = event.completion.text or "".join(parts)
                node.provider, node.model = event.completion.provider, event.completion.model
        node.pages = ask.cited_pages(node.answer, paper.page_count)
        node.status = "done"
    except LLMError as exc:
        node.answer = "".join(parts)
        node.status, node.error = "error", exc.message
        yield _sse("error", {"code": exc.code.value, "message": exc.message})
    except Exception as exc:  # keep the node usable; show a short message
        node.answer = "".join(parts)
        node.status, node.error = "error", f"Something went wrong ({type(exc).__name__})."
        yield _sse("error", {"code": "unknown", "message": node.error})
    await session.commit()
    yield _sse("done", node_out(node).model_dump(mode="json"))


def _streaming(gen: AsyncIterator[str]) -> StreamingResponse:
    return StreamingResponse(
        gen, media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )  # fmt: skip


@router.post("/papers/{paper_id}/ask")
async def ask_question(
    paper_id: uuid.UUID, body: AskIn, profile: ProfileDep, session: SessionDep,
    router_: RouterDep, settings: SettingsDep,
) -> StreamingResponse:  # fmt: skip
    """Ask about a selection (root), below an answer (followup) or from its "+" (branch).

    Streams Server-Sent Events: node, delta…, error?, done.
    """
    paper = await _paper(session, profile, paper_id)
    parent: QANode | None = None
    if body.relation == "root":
        if body.anchor_id is None:
            raise HTTPException(422, "A new question needs a selection (anchor_id).")
        anchor: Anchor = await _owned(session, Anchor, body.anchor_id, profile)
    else:
        if body.parent_id is None:
            raise HTTPException(422, "A follow-up or branch needs the answer it builds on.")
        parent = await _owned(session, QANode, body.parent_id, profile)
        anchor = await _owned(session, Anchor, parent.anchor_id, profile)
    if anchor.paper_id != paper.id or (parent and parent.paper_id != paper.id):
        raise HTTPException(422, "That selection belongs to another paper.")

    node = QANode(
        profile_id=profile.id, paper_id=paper.id, anchor_id=anchor.id,
        parent_id=parent.id if parent else None, relation=body.relation,
        question=body.question.strip(), answer="", status="answering", pages=[],
    )  # fmt: skip
    session.add(node)
    await session.commit()
    return _streaming(
        _answer_stream(node, paper, anchor, parent, profile, session, router_, settings)
    )


@router.post("/qa/{node_id}/regenerate")
async def regenerate(
    node_id: uuid.UUID, profile: ProfileDep, session: SessionDep, router_: RouterDep,
    settings: SettingsDep,
) -> StreamingResponse:  # fmt: skip
    """Answer the same question again (after an error, or with a different model)."""
    node: QANode = await _owned(session, QANode, node_id, profile)
    paper = await _paper(session, profile, node.paper_id)
    anchor: Anchor = await _owned(session, Anchor, node.anchor_id, profile)
    parent = await session.get(QANode, node.parent_id) if node.parent_id else None
    node.answer, node.status, node.error, node.pages = "", "answering", None, []
    await session.commit()
    return _streaming(
        _answer_stream(node, paper, anchor, parent, profile, session, router_, settings)
    )
